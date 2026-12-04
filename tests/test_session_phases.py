import unittest
from datetime import datetime

from fo_intelligence.session_phases import phase_at, session_policy, stock_session_context, observation_session


class PhaseTests(unittest.TestCase):
    def test_effective_dates_and_segment_closes(self):
        for day,cash_end,fo_end in [("2026-07-31","15:30","15:30"),("2026-08-03","15:15","15:40"),
                                    ("2026-12-04","15:15","15:40"),("2026-12-07","15:30","15:45")]:
            with self.subTest(day=day):
                self.assertIn(cash_end,session_policy(day,"cash",cas_eligible=True)["continuous_end"])
                self.assertIn(fo_end,session_policy(day)["continuous_end"])
        self.assertIn("15:30",session_policy("2026-12-07","index_options",index_expiry_day=True)["continuous_end"])
        self.assertIn("15:30",session_policy("2026-08-03","cash",cas_eligible=False)["continuous_end"])

    def test_auction_boundary_is_not_continuous(self):
        at=lambda t:datetime.fromisoformat("2026-12-03T"+t+"+05:30")
        self.assertEqual(phase_at(at("15:14:59"),"cash",cas_eligible=True)["phase"],"continuous")
        self.assertEqual(phase_at(at("15:15:00"),"cash",cas_eligible=True)["phase"],"closing_process")
        self.assertEqual(phase_at(at("15:15:00"))["phase"],"continuous")

    def test_preopen_is_indicative_and_options_not_preopen(self):
        stamp=datetime.fromisoformat("2026-12-03T09:05:00+05:30")
        self.assertEqual(phase_at(stamp,"cash",cas_eligible=True)["phase"],"preopen_indicative")
        self.assertEqual(phase_at(stamp)["phase"],"outside_continuous_session")
        self.assertEqual(phase_at(stamp,"stock_futures",futures_preopen_eligible=True)["phase"],"preopen_indicative")

    def test_unknown_and_special_calendars_fail_closed(self):
        self.assertEqual(session_policy("2027-01-04")["status"],"calendar_unverified")
        self.assertEqual(session_policy("2026-11-08")["status"],"special_hours_unverified")
        self.assertEqual(session_policy("2026-12-06")["status"],"closed_day")
        self.assertEqual(session_policy("2026-12-03","cash")["status"],"cash_cas_eligibility_unknown")
        with self.assertRaises(ValueError):phase_at(datetime(2026,12,3,9,20))

    def test_transport_hours_are_separate_from_legacy_research(self):
        from fo_intelligence.forward_paths import in_continuous_session
        for day,end in [("2026-12-04","15:40"),("2026-12-07","15:45")]:
            stamp=datetime.fromisoformat(day+"T15:35:00+05:30")
            context=stock_session_context(stamp)
            self.assertTrue(context["recovery_expected"])
            self.assertFalse(in_continuous_session(stamp))
            self.assertFalse(stock_session_context(datetime.fromisoformat(day+"T"+end+":00+05:30"))["recovery_expected"])
        preopen=stock_session_context(datetime.fromisoformat("2026-12-07T09:05:00+05:30"))
        self.assertTrue(preopen["capture_window"])
        self.assertFalse(preopen["recovery_expected"])
        for day in ("2026-12-06","2027-01-04","2026-11-08"):
            self.assertFalse(stock_session_context(datetime.fromisoformat(day+"T10:00:00+05:30"))["capture_window"])

    def test_annotation_keeps_source_and_receipt_phase_distinct(self):
        record=dict(kind="EQ",exchange_time="2026-12-07T15:29:59+05:30",received_at="2026-12-07T15:30:01+05:30")
        result=observation_session(record,cash_cas_eligible=True)
        self.assertEqual(result["source_phase"],"continuous")
        self.assertEqual(result["receipt_phase"],"closing_process")
        result=observation_session(dict(record,kind="CE"))
        self.assertEqual(result["receipt_phase"],"continuous")
        self.assertIn("15:45",result["continuous_end"])
