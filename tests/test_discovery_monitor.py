import unittest
from datetime import date
from types import SimpleNamespace
from fo_intelligence.discovery_monitor import allocate, selected_levels


def candidate(symbol="TEST", status="provisional"):
    levels=[]
    for side in ("CE","PE"):
        for rank,strike in enumerate((500,480,460),1):
            levels.append(dict(identity=f"NFO:{symbol}:2026-12-29:{side}:{strike}",side=side,strike=strike,
                               rank=rank,reference_reasons=["global_top_oi"],raw_oi=100000))
    return dict(symbol=symbol,previous_close=480,status=status,levels=levels)


class DiscoveryMonitorTests(unittest.TestCase):
    def universe(self,rows):
        contracts=[]
        for row in rows:
            for level in row["levels"]:
                contracts.append(SimpleNamespace(identity=level["identity"],token=100+len(contracts),expiry=date(2026,12,29)))
        return SimpleNamespace(equities={r["symbol"]:i+1 for i,r in enumerate(rows)},contracts=contracts)

    def test_keep_distant_leader_and_both_sides(self):
        row=candidate()
        refs=selected_levels(row)
        self.assertEqual(len(refs),6)
        self.assertEqual(sum(r["side"]=="CE" for r in refs),3)
        self.assertTrue(any(r["side"]=="CE" and r["strike"]==500 for r in refs))

    def test_capacity_reserves_pins_and_keeps_provisional_explicit(self):
        rows=[candidate("A"),candidate("B")]
        universe=self.universe(rows)
        report=dict(target_session="2026-12-07",results=rows)
        tokens,status=allocate(report,universe,{999}, {},"2026-12-07",limit=9,priority_symbols=["B"])
        self.assertIn(999,tokens)
        self.assertEqual(len(tokens),9)
        self.assertEqual(set(status["cash_symbols"]),{"A","B"})
        self.assertEqual(status["option_symbols"],["B"])
        self.assertEqual(status["capacity_waiting"],["A"])
        self.assertEqual(rows[1]["status"],"provisional")

    def test_wrong_day_excluded_and_unmapped_do_not_silently_subscribe(self):
        rows=[candidate("A","excluded"),candidate("B")]
        universe=self.universe(rows)
        universe.contracts=[]
        report=dict(target_session="2026-12-07",results=rows)
        self.assertEqual(allocate(report,universe,{999},{},"2026-12-08")[0],{999})
        tokens,status=allocate(report,universe,{999},{},"2026-12-07")
        self.assertEqual(tokens,{999,2})
        self.assertEqual(status["unmapped"],["B"])
        self.assertEqual(status["option_symbols"],[])

    def test_installed_references_override_revised_exclusions_and_preserve_pin_budget(self):
        rows = [candidate("A", "excluded"), candidate("B")]
        universe = self.universe(rows)
        retained = [dict(session="2026-12-07", symbol=row["symbol"], identity=level["identity"],
                         level=level["strike"]) for row in rows for level in row["levels"]]
        # A has disappeared from the newest report entirely; its retained
        # parents still need capture. B is now excluded, but likewise retained.
        report = dict(target_session="2026-12-07", results=[dict(rows[1], status="excluded")])
        tokens, status = allocate(report, universe, {999}, {}, "2026-12-07", limit=9,
                                  priority_symbols=["A"], installed_references=retained)
        self.assertEqual(tokens, {999, 1, 2, *range(100, 106)})
        self.assertEqual(status["option_symbols"], ["A"])
        self.assertEqual(status["capacity_waiting"], ["B"])
        # An explicitly empty installed cohort never falls back to new ranks.
        tokens, status = allocate(dict(report, results=rows), universe, {999}, {}, "2026-12-07",
                                  installed_references=[])
        self.assertEqual(tokens, {999})
        self.assertEqual(status["cash_symbols"], [])
