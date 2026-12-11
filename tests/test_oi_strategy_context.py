import copy
import unittest

from fo_intelligence.oi_strategy_context import classify_reaction


class StrategyContextTests(unittest.TestCase):
    def inputs(self):
        return (dict(state="rejection", side="CE", direction="bearish", observed_contact=True,
                     confirmed_at="2026-12-10T10:05:02+05:30", oi_quality="available",
                     oi_windows={"5": dict(available=True, change=1000, change_pct=2.0)}),
                dict(eligibility="provisional", reference_reasons=["global_top_oi"]))

    def test_call_rejection_and_mirrored_put_bounce_preserve_qualification(self):
        event, parent = self.inputs()
        before = copy.deepcopy((event, parent))
        for side, direction in (("CE", "bearish"), ("PE", "bullish")):
            result = classify_reaction(dict(event, side=side, direction=direction), parent)
            self.assertEqual(result["status"], "observed_match")
            self.assertEqual(result["source_qualification"], "provisional")
            self.assertEqual(result["oi_change_pct"], 2)
        self.assertEqual((event, parent), before)

    def test_zero_negative_and_missing_are_not_positive_matches(self):
        event, parent = self.inputs()
        for value in (0, -1):
            event["oi_windows"]["5"].update(change=value, change_pct=value)
            self.assertEqual(classify_reaction(event, parent)["status"], "not_matched")
        for value in (None, float("nan"), float("inf"), True, "2"):
            event["oi_windows"]["5"].update(change=1000, change_pct=value)
            self.assertEqual(classify_reaction(event, parent)["status"], "insufficient_evidence")

    def test_missing_contact_or_comparability_keeps_evidence_incomplete(self):
        event, parent = self.inputs()
        self.assertEqual(classify_reaction(dict(event, observed_contact=False), parent)["status"], "insufficient_evidence")
        self.assertEqual(classify_reaction(dict(event, oi_quality="unavailable"), parent)["status"], "insufficient_evidence")
        event["oi_windows"]["5"]["available"] = False
        self.assertEqual(classify_reaction(event, parent)["status"], "insufficient_evidence")

    def test_opposite_direction_and_unconfirmed_cross_are_not_matches(self):
        event, parent = self.inputs()
        self.assertEqual(classify_reaction(dict(event, direction="bullish"), parent)["status"], "not_matched")
        for state in ("touch", "overshoot", "accepted_break", "oi_burst", "interrupted"):
            self.assertEqual(classify_reaction(dict(event, state=state), parent)["status"], "not_applicable")
        self.assertEqual(classify_reaction(dict(event, state="opening_reaction"), parent)["status"], "observed_match")

    def test_no_future_return_used_to_classify(self):
        event, parent = self.inputs()
        expected = classify_reaction(event, parent)
        event["outcomes"] = {"15": {"directional_pct": -20}}
        self.assertEqual(classify_reaction(event, parent), expected)
        self.assertEqual(expected["evaluated_at"], event["confirmed_at"])
