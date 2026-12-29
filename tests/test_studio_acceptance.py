import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

from studio_acceptance import AcceptanceCapture, HitRow, check_b2, check_b6, evaluate_directory, read_hits
from studio_clock import BoardClock, SAMPLE_WINDOW_NS


class ClockTests(unittest.TestCase):
    def test_requires_recent_probes_and_prefers_the_fastest_round_trip(self):
        clock = BoardClock()
        clock.observe(10_000_000, 18_000_000, 3000)
        clock.observe(30_000_000, 32_000_000, 20000)
        self.assertIsNone(clock.estimate(32_000_000))
        clock.observe(50_000_000, 56_000_000, 42000)
        result = clock.estimate(56_000_000)
        self.assertEqual(result.offset_ns, 11_000_000)
        self.assertEqual(result.host_time_ns(50), 61_000_000)
        self.assertFalse(result.expired(32_000_001 + SAMPLE_WINDOW_NS))
        self.assertIsNone(clock.estimate(56_000_001 + SAMPLE_WINDOW_NS))

    def test_restart_clears_old_offset(self):
        clock = BoardClock()
        for n in range(3):
            sent = 500_000_000 * (n + 1)
            clock.observe(sent, sent + 1_000_000, sent // 1000)
        self.assertIsNotNone(clock.estimate(1_501_000_000))
        clock.observe(2_000_000_000, 2_002_000_000, 1000)
        self.assertIsNone(clock.estimate(2_002_000_000))

    def test_keeps_lock_through_missed_probes_until_last_sample_expires(self):
        clock = BoardClock()
        for n in range(3):
            sent = 1_000_000_000 * (n + 1)
            clock.observe(sent, sent + 2_000_000, sent // 1000)
        self.assertIsNotNone(clock.estimate(3_002_000_000))
        clock.observe(8_000_000_000, 8_030_000_000, 8_000_000)
        result = clock.estimate(8_030_000_000)
        self.assertEqual(result.observed_ns, 3_002_000_000)
        self.assertIsNone(clock.estimate(3_002_000_001 + SAMPLE_WINDOW_NS))
        clock.observe(10_000_000_000, 10_002_000_000, 10_000_000)
        self.assertIsNone(clock.estimate(10_002_000_000))


class AcceptanceTests(unittest.TestCase):
    def test_guided_windows_exclude_setup_and_late_hits(self):
        for mode, stick in (("B4_LIGHT", 2), ("B6", None)):
            capture = AcceptanceCapture(3_000_000_000, mode, stick)
            self.assertEqual(capture.end_ns, 13_000_000_000)
            for offset in (-1, 500, 9500, 10_000, 23_000):
                capture.record(2, capture.start_ns + offset * 1_000_000, 80, "军鼓")
            self.assertEqual([row.time_ms for row in capture.rows], [500, 9500])

    def test_wrong_hand_does_not_count_toward_roll(self):
        capture = AcceptanceCapture(0, "B5", 1)
        capture.record(2, 100_000_000, 120, "军鼓")
        self.assertEqual(capture.other_hits, 1)
        self.assertFalse(capture.rows)

    def test_b2_counts_missing_edges_missing_beat_and_duplicate(self):
        times = [1500, 1620, 2500, 4500] + list(range(5500, 18_501, 1000))
        hits = [HitRow(1, t, 80, "军鼓") for t in times]
        self.assertEqual(check_b2(hits, 20), (3, 1))
        self.assertEqual(check_b2([], 50), (50, 0))

    def test_saved_runs_feed_all_five_metrics(self):
        cases = [
            ("B2_20", 1, [(1, 500 + n * 1000, 80) for n in range(20)] + [(1, 600, 40)]),
            ("B3", None, [(1, 1000, 40), (2, 2000, 40), (2, 59_999, 40), (2, 60_000, 40)]),
            ("B4_LIGHT", 1, [(1, n * 500, 40) for n in range(10)]),
            ("B4_MEDIUM", 1, [(1, n * 500, 80) for n in range(10)]),
            ("B4_HEAVY", 1, [(1, n * 500, 120) for n in range(10)]),
            ("B5", 2, [(2, n * 250, 80) for n in range(12)]),
            ("B6", None, [(stick, n * 1000 + delta, 120) for n in range(10)
                         for stick, delta in ((1, 0), (2, 50))]),
        ]
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            for index, (mode, stick, hits) in enumerate(cases):
                capture = AcceptanceCapture(1_000_000_000, mode, stick)
                for source, ms, velocity in hits:
                    capture.record(source, capture.start_ns + ms * 1_000_000, velocity, "军鼓")
                capture.save(directory / f"HIT_20261215_00000{index}.log")
            b2, b3, b4, b5, b6 = evaluate_directory(directory)
            self.assertIn("100%，漏 0，重复 1，达标", b2)
            self.assertIn("合计 4，未达标", b3)
            self.assertIn("轻 40.0／中 80.0／重 120.0，达标", b4)
            self.assertIn("4.00 击/秒", b5)
            self.assertIn("10/10", b6)

    def test_capture_writes_one_common_timeline(self):
        capture = AcceptanceCapture(1_000_000_000)
        capture.record(2, 1_102_000_000, 40, "闭合踩镲")
        capture.record(1, 1_100_000_000, 80, "军鼓")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "HIT.log"
            capture.save(path)
            self.assertEqual(read_hits(path), [HitRow(1, 100, 80, "军鼓"), HitRow(2, 102, 40, "闭合踩镲")])

    def test_missing_time_stamp_invalidates_capture(self):
        capture = AcceptanceCapture(0)
        capture.record(1, None, 80, "军鼓")
        self.assertIsNotNone(capture.error)
        with self.assertRaises(ValueError):
            capture.save(Path("unused.log"))

    def test_b6_includes_50_ms_and_consumes_each_event_once(self):
        hits = [HitRow(stick, n * 500 + difference, 80, "鼓")
                for n in range(10)
                for stick, difference in ((1, 0), (2, 50 if n < 8 else 51))]
        result = check_b6(hits)
        self.assertEqual(len(result.pairs), 8)
        self.assertTrue(result.passed)
        competing = [HitRow(1, 0, 80, "鼓"), HitRow(1, 6, 80, "鼓"), HitRow(2, 3, 80, "鼓")]
        self.assertEqual(len(check_b6(competing).pairs), 1)

    def test_b6_rejects_extra_strikes_and_does_not_reuse_closest_event(self):
        extra = [HitRow(1, n * 100, 80, "鼓") for n in range(11)]
        with self.assertRaises(ValueError):
            check_b6(extra)
        hits = [HitRow(1, 100, 80, "鼓"), HitRow(1, 160, 80, "鼓"),
                HitRow(2, 60, 80, "鼓"), HitRow(2, 115, 80, "鼓")]
        self.assertEqual(len(check_b6(hits).pairs), 2)


if __name__ == "__main__":
    unittest.main()
