import copy
import csv
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import archive_magnum_prediction as archive
import model_experiment as model


class FifteenDrawTrialTests(unittest.TestCase):
    def test_december_four_same_digits_are_separate_from_exact_hits(self):
        day = "2026-12-04"
        records = {day: {"top3": ["7440", "7740", "7450"], "run_id": 7,
                         "recorded_at": day + "T12:00:00+08:00",
                         "experiment": {"version": model.TRIAL_VERSION,
                                        "models": {}, "ensemble_top3": ["9999"]}}}
        board = {"date": day, "prize_1": "4740", "prize_2": "0701", "prize_3": "7463"}
        for prefix in ("special", "consol"):
            board.update({f"{prefix}_{i}": f"{1000 + i:04d}" for i in range(1, 11)})
        report = model.evaluate_dual([board], records, 15, version=model.TRIAL_VERSION)
        self.assertEqual(report["hits"]["website"], {"top3": 0, "all23": 0})
        self.assertEqual(report["reordered_hits"]["website"], {"top3": 1, "all23": 1})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "boards.csv"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=board.keys())
                writer.writeheader()
                writer.writerow(board)
            with patch.dict(model.DATASETS, {"haolong": path}):
                details = model.trial_prediction_details("haolong", records)[0]
                self.assertEqual(details["matches"], [])
                self.assertEqual(details["reordered_matches"], [
                    {"number": "7440", "prize": "4740", "category": "prize", "position": 1}])
                board["consol_10"] = ""
                with path.open("w", newline="") as handle:
                    writer = csv.DictWriter(handle, fieldnames=board.keys())
                    writer.writeheader()
                    writer.writerow(board)
                self.assertEqual(model.trial_prediction_details("haolong", records)[0]["reordered_matches"], [])
        self.assertFalse(model.same_digits_different_order("7440", "7440"))
        self.assertFalse(model.same_digits_different_order("7440", "7740"))
        self.assertTrue(model.same_digits_different_order("0701", "1070"))

    def test_actual_clock_window_and_explicit_skip_reasons(self):
        today = date(2026, 12, 12)
        rows = [{"date": today - timedelta(days=1), "prizes": ["0123", "4567", "8901"]}]
        for hour, minute, expected in [(7, 59, "waiting_for_window"),
                                       (8, 0, "ready"), (15, 59, "ready"),
                                       (16, 0, "missed_window"), (23, 0, "missed_window")]:
            now = datetime(2026, 12, 12, hour, minute, tzinfo=archive.MYT)
            self.assertEqual(archive.lock_status({}, rows, now, "haolong"), expected)
        now = datetime(2026, 12, 12, 9, tzinfo=archive.MYT)
        self.assertEqual(archive.lock_status({}, [], now, "haolong"), "unsafe_input")
        self.assertEqual(archive.lock_status({}, [{"date": today}], now, "haolong"), "unsafe_input")
        self.assertEqual(archive.lock_status({str(today): {}}, rows, now, "haolong"), "already_locked")
        friday = datetime(2026, 12, 11, 17, tzinfo=archive.MYT)
        self.assertEqual(archive.lock_status({}, rows, friday, "magnum"), "not_draw_day")

    def test_missed_window_fails_required_run_without_writing_forecasts(self):
        now = datetime(2026, 12, 12, 16, tzinfo=archive.MYT)
        rows = [{"date": date(2026, 12, 11), "prizes": ["0123", "4567", "8901"]}]
        with patch.object(sys, "argv", ["archive", "--require-today"]), \
             patch.object(archive, "datetime") as clock, \
             patch.object(archive, "read_archive", return_value={}), \
             patch.object(archive, "read_draws", return_value=rows), \
             patch.object(archive, "archive_path") as output, \
             patch.dict(archive.os.environ, {"GITHUB_RUN_ID": "7"}):
            clock.now.return_value = now
            with self.assertRaises(SystemExit) as failure:
                archive.main()
            self.assertEqual(failure.exception.code, 1)
            output.assert_not_called()

    def test_all_operators_start_new_version_without_waiting_for_old_target(self):
        today = model.TRIAL_START
        rows = [{"date": today - timedelta(days=1), "prizes": ["0123", "4567", "8901"]}]
        now = datetime(today.year, today.month, today.day, 4, 30, tzinfo=timezone.utc)
        old = {"2026-11-29": {"top3": ["0000", "1111", "2222"],
                              "experiment": {"version": model.DUAL_VERSION,
                                             "models": {}, "ensemble_top3": []}}}
        for operator in model.OPERATORS:
            records = copy.deepcopy(old)
            with patch.object(archive, "is_draw_day", return_value=True), patch.object(
                archive, "predict_experiment",
                return_value={"version": model.VERSION, "models": {},
                              "ensemble_top3": ["0000", "1111", "2222"]}
            ):
                self.assertTrue(archive.archive_prediction(records, rows, now, 7, operator=operator))
            entry = records[str(today)]
            self.assertEqual(entry["experiment"]["version"], model.TRIAL_VERSION)
            self.assertEqual(entry["trial"]["target"], 15)
            self.assertEqual(records["2026-11-29"], old["2026-11-29"])
            self.assertFalse(archive.archive_prediction(records, rows, now, 8, operator=operator))

    def test_stops_locking_after_fifteen(self):
        records = {str(model.TRIAL_START + timedelta(days=i)): {
            "experiment": {"version": model.TRIAL_VERSION}} for i in range(15)}
        original = copy.deepcopy(records)
        today = model.TRIAL_START + timedelta(days=15)
        rows = [{"date": today - timedelta(days=1), "prizes": ["0123", "4567", "8901"]}]
        now = datetime(today.year, today.month, today.day, 4, 30, tzinfo=timezone.utc)
        self.assertFalse(archive.archive_prediction(records, rows, now, 8, operator="haolong"))
        self.assertEqual(records, original)

    def test_full_prize_scoring_uses_only_new_fifteen_and_waits_for_complete_boards(self):
        records = {}
        boards = []
        for offset in range(16):
            day = str(model.TRIAL_START + timedelta(days=offset))
            records[day] = {"top3": ["0001", "0002", "0003"], "run_id": 1,
                            "recorded_at": day + "T12:00:00+08:00",
                            "experiment": {"version": model.TRIAL_VERSION,
                                           "models": {}, "ensemble_top3": ["9999", "8888", "7777"]}}
            board = {"date": day}
            for prefix, numbers in (
                ("prize", ["0001", "1000", "1001"]),
                ("special", ["0002"] + [f"{i:04d}" for i in range(2000, 2009)]),
                ("consol", ["0003"] + [f"{i:04d}" for i in range(3000, 3009)]),
            ):
                board.update({f"{prefix}_{i}": n for i, n in enumerate(numbers, 1)})
            boards.append(board)
        records["2026-11-29"] = {"experiment": {"version": model.DUAL_VERSION}}
        boards[0]["consol_10"] = ""
        result = model.evaluate_dual(boards, records, 15, version=model.TRIAL_VERSION)
        self.assertEqual((result["locked"], result["settled"], result["pending"]), (15, 14, 1))
        self.assertEqual(result["hits"]["website"], {"top3": 14, "all23": 14})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "boards.csv"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=boards[0].keys())
                writer.writeheader()
                writer.writerows(boards)
            with patch.dict(model.DATASETS, {"haolong": path}):
                details = model.trial_prediction_details("haolong", records)
                self.assertEqual(len(details), 15)
                self.assertFalse(details[-1]["complete"])
                self.assertEqual(details[0]["matches"],
                    [{"number": "0001", "category": "prize"},
                     {"number": "0002", "category": "special"},
                     {"number": "0003", "category": "consol"}])
                report = model.active_trial_summary("haolong", records)
                self.assertEqual(report["status"], "collecting")
