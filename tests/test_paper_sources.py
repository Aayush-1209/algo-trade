"""Saved event references retain original facts without changing live data."""
import copy
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fo_intelligence.feed import IST
from fo_intelligence.paper_sources import EventSources, MAX_SOURCE_BYTES


def at(hour=10, minute=0):
    return datetime(2026, 11, 27, hour, minute, tzinfo=IST)


def event(**changes):
    saved = dict(symbol="TESTCO", window_minutes=5, as_of=at(9, 59).isoformat(),
                 confirmed_at=at().isoformat(), direction="bullish", state="Observed change",
                 rule_version="observed-change-0.1", oi_change=0, oi_change_pct=.6,
                 price_change_pct=.2, evidence=["Same-contract recorded observations."],
                 comparison={"baseline_oi":100, "current_oi":100, "volume_change":None})
    saved.update(changes)
    return saved


class PaperSourceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "events.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE events(mode TEXT,symbol TEXT,window INTEGER,stamp TEXT,payload TEXT,PRIMARY KEY(mode,symbol,window,stamp))")
        self.sources = EventSources(self.path)

    def insert(self, payload=None, mode="live", **key_changes):
        payload = event() if payload is None else payload
        key = dict(symbol=payload.get("symbol", "TESTCO"), window=payload.get("window_minutes", 5),
                   stamp=payload.get("as_of", at(9, 59).isoformat()))
        key.update(key_changes)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO events VALUES(?,?,?,?,?)", (
                mode, key["symbol"], key["window"], key["stamp"], json.dumps(payload)))

    def test_identity_survives_restart_json_order_and_preserves_zero_null(self):
        payload = event()
        self.insert(payload)
        first = self.sources.list(now=at())[0]
        self.assertEqual(first["mode"], "live")
        self.assertEqual(first["event"]["oi_change"], 0)
        self.assertIsNone(first["event"]["comparison"]["volume_change"])
        self.assertEqual(first, EventSources(self.path).get(first["id"], now=at()))
        reordered = dict(reversed(list(payload.items())))
        self.insert(reordered)
        self.assertEqual(first["id"], self.sources.list(now=at())[0]["id"])
        self.assertEqual(first["event"], payload)

    def test_modes_have_distinct_ids_and_lookup_cannot_cross_mode(self):
        self.insert()
        live = self.sources.list(now=at())[0]
        demo = EventSources(self.path, "demo")
        self.assertEqual(demo.list(now=at()), [])
        with self.assertRaises(ValueError):
            demo.get(live["id"], now=at())
        self.insert(mode="demo")
        self.assertNotEqual(demo.list(now=at())[0]["id"], live["id"])

    def test_payload_change_invalidates_old_reference(self):
        self.insert()
        identity = self.sources.list(now=at())[0]["id"]
        self.insert(event(oi_change=1))
        self.assertNotEqual(identity, self.sources.list(now=at())[0]["id"])
        with self.assertRaises(ValueError):
            self.sources.get(identity, now=at())

    def test_future_naive_and_confirmation_before_source_are_excluded(self):
        cases = [event(confirmed_at=at(10, 1).isoformat()),
                 event(as_of=at(10, 1).isoformat(), confirmed_at=at(10, 2).isoformat()),
                 event(as_of="2026-11-27T09:59:00"),
                 event(confirmed_at="2026-11-27T10:00:00"),
                 event(confirmed_at=at(9, 58).isoformat())]
        for payload in cases:
            with self.subTest(payload=payload):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM events")
                self.insert(payload)
                self.assertEqual(self.sources.list(now=at()), [])

    def test_malformed_or_oversize_evidence_is_excluded_not_truncated(self):
        cases = [event(oi_change=float("nan")), event(comparison={"price":float("inf")}),
                 event(evidence=["x" * MAX_SOURCE_BYTES]), event(state="Confirming persistence"),
                 event(rule_version=None), event(direction="sideways"), event(window_minutes=True),
                 event(session="2026-11-26"), event(evidence="Not a list"),
                 event(evidence=[{}]), event(comparison="Not an object")]
        for payload in cases:
            with self.subTest(payload=payload):
                with closing(sqlite3.connect(self.path)) as db, db:
                    db.execute("DELETE FROM events")
                self.insert(payload)
                self.assertEqual(self.sources.list(now=at()), [])
        self.insert(event(), symbol="DIFFERENT")
        self.assertEqual(self.sources.list(now=at()), [])

    def test_filter_validation_order_limit_and_ist_session(self):
        self.insert()
        self.insert(event(symbol="SECOND", as_of=at(9, 58).isoformat()))
        # UTC date differs; catalog sessions always use exchange-local IST.
        utc_stamp = datetime(2026, 11, 26, 20, 0, tzinfo=timezone.utc).isoformat()
        self.insert(event(symbol="EARLY", as_of=utc_stamp, confirmed_at=utc_stamp))
        self.assertEqual([row["symbol"] for row in self.sources.list(session="2026-11-27", now=at())],
                         ["TESTCO", "SECOND", "EARLY"])
        self.assertEqual(len(self.sources.list(limit=1, now=at())), 1)
        self.assertEqual(self.sources.list(symbol="SECOND", now=at())[0]["symbol"], "SECOND")
        for kwargs in ({"symbol":"bad'"}, {"session":"20261127"}, {"session":"2026-02-30"},
                       {"limit":True}, {"limit":0}, {"limit":501}, {"now":datetime(2026, 11, 27)}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.sources.list(**kwargs)
        for invalid in (None, "", "g" * 64, 3):
            with self.assertRaises(ValueError):
                self.sources.get(invalid)

    def test_missing_db_and_missing_table_are_read_only_empty(self):
        missing = self.path.parent / "missing" / "missing.sqlite3"
        self.assertEqual(EventSources(missing).list(now=at()), [])
        self.assertFalse(missing.exists())
        self.assertFalse(missing.parent.exists())
        empty = self.path.parent / "empty.sqlite3"
        with closing(sqlite3.connect(empty)) as db:
            pass
        before = empty.read_bytes()
        self.assertEqual(EventSources(empty).list(now=at()), [])
        self.assertEqual(empty.read_bytes(), before)

    def test_annotation_requires_exact_saved_card_and_does_not_mutate(self):
        saved = event()
        self.insert(saved)
        current = copy.deepcopy(saved)
        del current["confirmed_at"]
        cards = [current, dict(current, state="Confirming persistence"),
                 dict(current, as_of=at(10, 1).isoformat()), dict(current, oi_change=1),
                 dict(current, source_event_id="spoofed", oi_change=2), saved]
        before = copy.deepcopy(cards)
        annotated = self.sources.annotate(cards, now=at())
        identity = self.sources.list(now=at())[0]["id"]
        self.assertEqual(annotated[0]["source_event_id"], identity)
        self.assertEqual(annotated[-1]["source_event_id"], identity)
        for card in annotated[1:-1]:
            self.assertNotIn("source_event_id", card)
        self.assertEqual(cards, before)
        self.assertNotIn("source_event_id", saved)

    def test_annotation_uses_key_lookups_and_database_stays_unchanged(self):
        self.insert()
        before = self.path.read_bytes()
        with patch.object(self.sources, "_rows", wraps=self.sources._rows) as reads:
            self.sources.annotate([event()], now=at())
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(reads.call_args.kwargs["keys"], [("TESTCO", 5, at(9, 59).isoformat())])
        self.sources.list(now=at())
        self.sources.get(self.sources.list(now=at())[0]["id"], now=at())
        self.assertEqual(self.path.read_bytes(), before)

    def test_annotation_failure_keeps_live_cards_but_explicit_reads_report_error(self):
        original = event(source_event_id="previous-link")
        with patch.object(self.sources, "_rows", side_effect=ValueError("Saved events unavailable")):
            cards = self.sources.annotate([original], now=at())
            self.assertEqual(cards, [event()])
            self.assertEqual(original["source_event_id"], "previous-link")
            with self.assertRaisesRegex(ValueError, "Saved events unavailable"):
                self.sources.list(now=at())
            with self.assertRaisesRegex(ValueError, "Saved events unavailable"):
                self.sources.get("0" * 64, now=at())


if __name__ == "__main__":
    unittest.main()
