import unittest

from technocore_capacity_watch import Sample, analyze, human_duration, sample_from_payload


class CapacityWatchTests(unittest.TestCase):
    def test_sample_from_payload(self):
        sample = sample_from_payload(
            {
                "total": 8_500,
                "capacity": 10_240,
                "notes": {"total": 220_000, "capacity": 327_680},
            },
            100.0,
        )
        self.assertEqual(sample.rooms_total, 8_500)
        self.assertEqual(sample.notes_capacity, 327_680)

    def test_positive_velocity_and_eta(self):
        previous = Sample(100.0, 8_000, 10_000, 20_000, 30_000)
        current = Sample(160.0, 8_100, 10_000, 20_060, 30_000)
        result = analyze(current, previous)
        self.assertEqual(result["rooms"]["net_change_per_minute"], 100.0)
        self.assertEqual(result["rooms"]["eta_to_full_seconds"], 1140.0)
        self.assertEqual(result["notes"]["net_change_per_minute"], 60.0)

    def test_reaping_has_no_full_eta(self):
        previous = Sample(100.0, 9_000, 10_000, 25_000, 30_000)
        current = Sample(160.0, 8_500, 10_000, 24_000, 30_000)
        result = analyze(current, previous)
        self.assertLess(result["rooms"]["net_change_per_minute"], 0)
        self.assertIsNone(result["rooms"]["eta_to_full_seconds"])

    def test_first_sample_has_unknown_velocity(self):
        current = Sample(160.0, 8_500, 10_000, 24_000, 30_000)
        result = analyze(current, None)
        self.assertIsNone(result["rooms"]["net_change_per_minute"])

    def test_human_duration(self):
        self.assertEqual(human_duration(None), "unknown")
        self.assertEqual(human_duration(120), "2.0m")
        self.assertEqual(human_duration(7200), "2.0h")


if __name__ == "__main__":
    unittest.main()
