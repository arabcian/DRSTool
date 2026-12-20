"""Regression fixtures for FLM's session and measurement semantics."""
import csv
import tempfile
import unittest
from pathlib import Path

from drstool_core.frame_statistics import metrics
from drstool_core.frametime_csv import capture_state, load_frametimes, load_run_timing, load_session_metrics

HEADER = ('flip_ns,interval_ns,is_fake,is_hitch,slot,mfg,slot_mean_ns,pacing,present_id,'
          'arrival_ns,input_interval_ns,held,wait_ns,previous_wait_ns,estimated_fake,'
          'mfg_confidence,source,event,lost,session_id').split(',')


def row(i, session='launch-A', event='frame', duration=8_000_000, lost=0):
    return [i * 8_000_000, duration, -1, 0, i, 2, 8_000_000, 1, i,
            i * 8_000_000, 8_000_000, 0, 0, 0, i % 2, 70, 'display_timing', event, lost, session]


def write(path, rows, append=False):
    with path.open('a' if append else 'w', newline='') as fh:
        writer = csv.writer(fh)
        if not append:
            writer.writerow(HEADER)
        writer.writerows(rows)


class FlmCaptureQualityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'run.csv'

    def test_long_gap_and_loss_are_not_fake_frame_intervals(self):
        write(self.path, [row(i) for i in range(1, 21)] + [
            row(21, event='long_gap', duration=300_000_000),
            row(22, event='immediate', duration=0, lost=1),
            row(23, event='loss_total', duration=0, lost=2),
            row(24, event='summary', duration=0)])
        data = load_frametimes(str(self.path))
        self.assertEqual(data['ft'], [8.0] * 20)
        self.assertEqual(data['extra']['FLM long gaps'], 1)
        self.assertEqual(data['extra']['FLM gap duration (ms)'], 300)
        self.assertEqual(data['extra']['FLM dropped submissions/records'], 2)
        self.assertEqual(data['extra']['FLM frames of unknown origin'], 20)
        self.assertEqual(data['extra']['FLM estimated generated frames'], 10)
        kind, result = load_session_metrics(str(self.path), None)
        self.assertEqual(kind, 'flm')
        self.assertEqual(result['frames'], 20)
        self.assertEqual(result['flm_quality']['verified_generated'], 0)
        self.assertEqual(result['flm_quality']['valid_intervals'], 20)
        self.assertAlmostEqual(result['flm_quality']['intervals_per_submission'], 20 / 24)
        self.assertTrue(result['flm_quality']['incomplete'])
        from scripts.compare_captures import load
        warnings = []
        self.assertEqual(load(self.path, warnings), [8.0] * 20)
        self.assertEqual(len(warnings), 1)
        timing = load_run_timing(str(self.path))[1]
        self.assertEqual(timing.average_fps, 125)
        self.assertTrue(timing.quality_warning)
        from drstool_core.benchmark import compare_repeat_summaries
        self.assertFalse(compare_repeat_summaries([timing] * 3, [timing] * 3,
                                                same_scene_confirmed=True)['comparable'])

    def test_same_inode_growing_rewrite_uses_all_rows(self):
        write(self.path, [row(i) for i in range(1, 81)])
        before = capture_state(self.path)
        write(self.path, [row(i, session='launch-B') for i in range(1, 161)])
        self.assertEqual(capture_state(self.path)[:2], before[:2])
        self.assertEqual(load_session_metrics(str(self.path), before)[1]['frames'], 160)

    def test_actual_append_uses_only_new_rows(self):
        write(self.path, [row(i) for i in range(1, 81)])
        before = capture_state(self.path)
        write(self.path, [row(i) for i in range(81, 161)], append=True)
        self.assertEqual(load_session_metrics(str(self.path), before)[1]['frames'], 80)
        with self.assertRaises(ValueError):
            load_session_metrics(str(self.path), capture_state(self.path))

    def test_legacy_growing_rewrite_with_changed_prefix(self):
        self.path.write_text('flip_ns,interval_ns\n' + '1,8000000\n' * 80)
        before = capture_state(self.path)
        self.path.write_text('flip_ns,interval_ns\n' + '1,16000000\n' * 160)
        result = load_session_metrics(str(self.path), before)[1]
        self.assertEqual(result['frames'], 160)
        self.assertEqual(result['average_fps'], 62.5)

    def test_rewritten_capture_does_not_count_partial_final_row(self):
        write(self.path, [row(i) for i in range(1, 81)])
        before = capture_state(self.path)
        write(self.path, [row(i, session='launch-B') for i in range(1, 161)])
        with self.path.open('a') as fh:
            fh.write('9999,8000000')
        self.assertEqual(load_session_metrics(str(self.path), before)[1]['frames'], 160)

    def test_nearest_rank(self):
        for n in (99, 100, 101, 200):
            self.assertEqual(metrics(list(range(1, n + 1)))['p99_ms'], (99 * n - 1) // 100 + 1)


if __name__ == '__main__':
    unittest.main()
