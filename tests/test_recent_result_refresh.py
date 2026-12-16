import csv
import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import refresh_recent_results as refresh


class RecentResultRefreshTests(unittest.TestCase):
    def test_delayed_run_uses_actual_clock_across_midnight_and_evening_cutoff(self):
        for hour, minute, expected in [(0, 1, date(2026, 12, 16)),
                                       (19, 59, date(2026, 12, 16)),
                                       (20, 0, date(2026, 12, 17))]:
            now = datetime(2026, 12, 17, hour, minute, tzinfo=refresh.MYT)
            calls = []
            self.assertTrue(refresh.run_refresh(now,
                magnum_update=lambda day: calls.append(day),
                other_refresh=lambda stamp: calls.append(stamp),
                check=lambda day: []))
            self.assertEqual(calls, [expected, now])

    def test_one_source_failure_does_not_skip_other_operators(self):
        calls = []
        def broken(day):
            raise ValueError("source unavailable")
        self.assertFalse(refresh.run_refresh(datetime.now(refresh.MYT),
            magnum_update=broken, other_refresh=lambda now: calls.append("others"),
            check=lambda day: []))
        self.assertEqual(calls, ["others"])

    def test_missing_or_duplicate_boards_cannot_report_success(self):
        day = date(2026, 12, 16)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "haolong.csv"
            board = {"date": str(day)}
            for prefix, count in [("prize", 3), ("special", 10), ("consol", 10)]:
                board.update({f"{prefix}_{i}": f"{1000+i:04d}" for i in range(1, count+1)})
            def write(rows):
                with path.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=board)
                    writer.writeheader()
                    writer.writerows(rows)
            datasets = {"haolong": path}
            (root / "haolong-live.json").write_text(json.dumps({str(day): {}}))
            write([board])
            self.assertEqual(refresh.missing_boards(day, datasets=datasets, archive_dir=root), [])
            incomplete = dict(board, consol_10="")
            write([incomplete])
            self.assertEqual(refresh.missing_boards(day, datasets=datasets, archive_dir=root),
                             [("haolong", str(day))])
            write([board, board])
            with self.assertRaisesRegex(ValueError, "duplicate dates"):
                refresh.missing_boards(day, datasets=datasets, archive_dir=root)
        self.assertFalse(refresh.run_refresh(datetime.now(refresh.MYT),
            magnum_update=lambda day: None, other_refresh=lambda now: None,
            check=lambda day: [("haolong", str(day))]))
