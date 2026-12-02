"""Offline end-to-end replay checks with synthetic final-file rows."""
import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fo_intelligence import backtest
from fo_intelligence.eod import COMMON, FO_COLUMNS
from fo_intelligence.research_store import ResearchStore
from fo_intelligence.sessions import next_session, previous_sessions


SIGNAL = "2026-06-25"
TARGET = "2026-06-29"  # Friday holiday, followed by a weekend
LATER = "2026-06-30"
SYMBOLS = ("BULL", "BEAR", "FLAT")
SIGNAL_CLOSE = {"BULL": 103, "BEAR": 97, "FLAT": 100}
TARGET_BARS = {"BULL": (100, 104, 98, 102), "BEAR": (100, 101, 95, 96),
               "FLAT": (100, 101, 99, 100)}


def csv_rows(rows):
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=sorted(COMMON | FO_COLUMNS | {"SctySrs"}))
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def files(day, *, cash_omit=(), overrides=None, new_member=False):
    cash, derivatives = [], []
    for symbol in SYMBOLS + (("NEW",) if new_member else ()):
        previous, volume = 100, 2_000_000
        op, hi, lo, close = 100, 101, 99, 100
        if day == SIGNAL:
            close = SIGNAL_CLOSE[symbol]
            hi, lo = max(hi, close + 1), min(lo, close - 1)
            volume *= 2 if symbol != "FLAT" else 1
        if day == TARGET and symbol in SYMBOLS:
            previous = SIGNAL_CLOSE[symbol]
            op, hi, lo, close = TARGET_BARS[symbol]
        if day == LATER:
            previous = TARGET_BARS[symbol][3]
        row = dict(BizDt=day, Sgmt="CM", Src="NSE", SsnId="F1", TckrSymb=symbol, FinInstrmTp="STK",
                   SctySrs="EQ", OpnPric=op, HghPric=hi, LwPric=lo, ClsPric=close,
                   PrvsClsgPric=previous, TtlTradgVol=volume, TtlTrfVal=volume*100)
        row.update((overrides or {}).get(symbol, {}))
        if symbol not in cash_omit:
            cash.append(row)
        future = dict(row, Sgmt="FO", SctySrs="", FinInstrmTp="STF", XpryDt="2026-07-28",
                      NewBrdLotQty=100, OpnIntrst=110_000 if day == SIGNAL else 100_000)
        derivatives.append(future)
        for side, sign in (("CE", 1), ("PE", -1)):
            for distance, oi in ((1, 2000), (1.25, 1000)):
                derivatives.append(dict(future, FinInstrmTp="STO", OptnTp=side,
                                        StrkPric=close+sign*distance, OpnIntrst=oi))
    return csv_rows(cash), csv_rows(derivatives)


class BacktestTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = ResearchStore(Path(temporary.name) / "research.sqlite3")

    def add(self, day, **kwargs):
        return self.store.import_eod(*files(day, **kwargs), day)

    def warmup(self, *, skip=None, missing_symbol=None):
        days = previous_sessions(SIGNAL, 20)
        for day in days:
            if day != skip:
                self.add(day, cash_omit=[missing_symbol] if missing_symbol and day == days[0] else [])

    def run_signal(self, **options):
        result = backtest.run_backtest(self.store, SIGNAL, SIGNAL, **options)
        return backtest.get_backtest(self.store, result["id"])

    def test_signed_returns_breadth_controls_matched_walls_and_cost(self):
        self.warmup()
        self.add(SIGNAL)
        self.add(TARGET, new_member=True)
        run = self.run_signal(cost_bps=10)
        day, report = run["days"][0], run["report"]
        self.assertEqual((run["status"], day["target_session"]), ("complete", TARGET))
        self.assertEqual([day[k] for k in ("advances", "declines", "unchanged")], [1, 1, 1])
        self.assertEqual(day["universe_count"], 3)
        self.assertAlmostEqual(day["market_open_close_pct"], -2/3)
        rows = {r["symbol"]: r for r in run["rows"]}
        self.assertEqual(set(rows), set(SYMBOLS))
        self.assertEqual((rows["BEAR"]["bias"], rows["BULL"]["bias"]), ("bearish", "bullish"))
        self.assertAlmostEqual(rows["BULL"]["gap_pct"], (100/103-1)*100)
        self.assertAlmostEqual(rows["BULL"]["market_relative_pct"], 2+2/3)
        self.assertAlmostEqual(rows["BEAR"]["market_relative_pct"], 4-2/3)
        for stats in (report["selected"], report["price_volume_control"], report["splits"]["development"]):
            self.assertEqual(stats["count"], 2)
            self.assertAlmostEqual(stats["mean_gross_pct"], 3)
            self.assertAlmostEqual(stats["mean_net_pct"], 2.9)
            self.assertAlmostEqual(stats["median_net_pct"], 2.9)
            self.assertAlmostEqual(stats["mean_mfe_pct"], 4.5)
            self.assertAlmostEqual(stats["mean_mae_pct"], -1.5)
            self.assertEqual(stats["positive_net_fraction"], 1)
        pairs = rows["BULL"]["wall_tests"]
        call = next(p for p in pairs if p["side"] == "CE")
        self.assertEqual((call["wall"], call["control"]), (104, 104.25))
        self.assertTrue(call["wall_reached_or_exceeded"])
        self.assertFalse(call["control_reached_or_exceeded"])
        self.assertFalse(call["wall_close_through"])
        self.assertEqual(report["h1"]["pairs"], 6)
        self.assertEqual(run["total_rows"], 3)
        self.assertEqual(backtest.get_backtest(self.store, run["id"], offset=2, limit=1)["rows"][0]["symbol"], "FLAT")
        self.assertEqual(backtest.recent_backtests(self.store)[0]["id"], run["id"])

    def test_outcome_filters_share_pagination_count_without_changing_report(self):
        self.warmup()
        self.add(SIGNAL)
        self.add(TARGET)
        run = self.run_signal(limit=2)
        identity = run["id"]
        filters = {"selected_only": True, "signal_session": SIGNAL}
        page = backtest.get_backtest(self.store, identity, offset=1, limit=1, **filters)
        self.assertEqual(page["filters"], filters)
        self.assertEqual((page["total_rows"], [r["symbol"] for r in page["rows"]]), (2, ["BULL"]))
        self.assertEqual(page["report"], run["report"])
        symbol = backtest.get_backtest(self.store, identity, symbol="  bull ", **filters)
        self.assertEqual(symbol["filters"]["symbol"], "BULL")
        self.assertEqual(symbol["total_rows"], 1)
        self.assertEqual(backtest.get_backtest(self.store, identity, symbol="FLAT", **filters)["rows"], [])
        self.assertEqual(backtest.get_backtest(self.store, identity, signal_session=TARGET)["total_rows"], 0)
        self.assertEqual(backtest.get_backtest(self.store, identity, symbol="BU")["total_rows"], 0)
        with self.assertRaises(ValueError):
            backtest.get_backtest(self.store, identity, symbol="%")
        with self.assertRaises(ValueError):
            backtest.get_backtest(self.store, identity, signal_session="2026-99-01")

    def test_first_revisions_and_cutoff_are_frozen_before_evaluation(self):
        self.warmup()
        signal_id = self.add(SIGNAL)["import_id"]
        target_id = self.add(TARGET)["import_id"]
        self.add(SIGNAL, overrides={"BULL": {"ClsPric": 102}})
        self.add(TARGET, overrides={"BULL": {"ClsPric": 98}})
        with patch.object(backtest, "scan_imports", wraps=backtest.scan_imports) as scan:
            first = self.run_signal()
        feature_dates = [p["session"] for p in scan.call_args.args[0]]
        self.assertEqual(feature_dates, previous_sessions(SIGNAL, 20) + [SIGNAL])
        self.assertEqual([first["days"][0][k] for k in ("signal_import_id", "target_import_id")], [signal_id, target_id])
        self.assertNotIn(target_id, first["days"][0]["scan_import_ids"])
        self.assertEqual(len(first["source_manifest"]), 22)
        row = next(r for r in first["rows"] if r["symbol"] == "BULL")
        self.assertEqual((row["selection_close"], row["next_close"]), (103, 102))
        self.add(LATER)
        self.assertEqual(self.run_signal(), first)
        changed = self.run_signal(cost_bps=50)
        self.assertNotEqual(changed["id"], first["id"])
        self.assertEqual(changed["days"][0]["scan_input_hash"], first["days"][0]["scan_input_hash"])

    def test_exact_missing_target_and_holdout_boundary(self):
        self.warmup()
        self.add(SIGNAL)
        self.add(LATER)
        missing = self.run_signal()
        self.assertEqual(next_session(SIGNAL), TARGET)
        self.assertEqual(missing["days"][0]["status"], "missing_target_session")
        self.assertTrue(all(r["next_close"] is None for r in missing["rows"]))
        self.assertEqual(missing["report"]["selected"]["count"], 0)
        self.assertIsNone(missing["report"]["selected"]["mean_net_pct"])
        self.assertEqual(missing["report"]["coverage"]["scorable_days"], 0)
        gap = backtest.run_backtest(self.store, SIGNAL, TARGET)
        self.assertEqual(gap["days"][1]["status"], "missing_signal_session")
        self.add(TARGET)
        divided = backtest.run_backtest(self.store, SIGNAL, TARGET, holdout_start=TARGET)
        self.assertEqual([d["split"] for d in divided["days"]], ["boundary", "holdout"])
        for key in ("splits", "control_splits"):
            self.assertEqual(divided["report"][key]["boundary"]["count"], 2)
            self.assertEqual(divided["report"][key]["development"]["count"], 0)

    def test_missing_warmup_and_partial_universe_keep_eligibility_explicit(self):
        earliest = previous_sessions(SIGNAL, 20)[0]
        self.warmup(skip=earliest)
        self.add(SIGNAL)
        self.add(TARGET)
        unavailable = self.run_signal()
        self.assertEqual(unavailable["days"][0]["status"], "incomplete_scan_inputs")
        self.assertTrue(all(row["stage"] == "insufficient_history" for row in unavailable["rows"]))
        self.add(earliest, overrides={"FLAT": {"ClsPric": 99}})
        partial = self.run_signal()
        self.assertEqual(partial["days"][0]["unscorable_symbols"], ["FLAT"])
        self.assertEqual(partial["report"]["selected"]["count"], 0)
        self.assertEqual(partial["report"]["incomplete_scan_selected"]["count"], 2)
        self.assertEqual(partial["report"]["price_volume_control"]["count"], 0)

    def test_partial_target_and_discontinuous_prices_have_explicit_denominators(self):
        self.warmup()
        self.add(SIGNAL)
        self.add(TARGET, cash_omit=["FLAT"], overrides={"BULL": {"PrvsClsgPric": 50}})
        run = self.run_signal()
        rows = {row["symbol"]: row for row in run["rows"]}
        self.assertEqual(run["days"][0]["status"], "partial_outcome_coverage")
        self.assertEqual(rows["FLAT"]["outcome_status"], "missing_target_stock")
        self.assertEqual(rows["BULL"]["outcome_status"], "previous_close_mismatch_or_missing")
        self.assertIsNone(rows["BULL"]["net_directional_pct"])
        self.assertIsNone(rows["BEAR"]["market_relative_pct"])
        self.assertEqual(run["report"]["selected"]["count"], 1)
        self.assertEqual(run["report"]["selected"]["market_relative_count"], 0)
        self.assertEqual(run["report"]["market"]["days"], 0)
        self.assertEqual(run["days"][0]["market_coverage"], 1/3)

    def test_untraded_and_inconsistent_target_bars(self):
        self.warmup()
        self.add(SIGNAL)
        self.add(TARGET, overrides={"BULL": {"TtlTradgVol": 0}, "BEAR": {"HghPric": 99}})
        run = self.run_signal()
        for row in run["rows"]:
            if row["symbol"] in ("BULL", "BEAR"):
                self.assertEqual(row["outcome_status"], "inconsistent_or_untraded_target_bar")
                self.assertIsNone(row["gross_directional_pct"])
        self.assertEqual(run["report"]["selected"]["count"], 0)
