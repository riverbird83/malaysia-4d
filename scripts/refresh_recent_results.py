"""Retry all operators using the actual MYT clock and verify locked prize boards."""
import csv
import json
import re
from collections import Counter
from datetime import date, datetime, timedelta, timezone

from archive_magnum_prediction import is_draw_day
from prediction_engine import DATASETS, ROOT
from update_other_top3 import refresh

MYT = timezone(timedelta(hours=8))


def result_cutoff(now):
    local = now.astimezone(MYT)
    return local.date() - timedelta(days=local.hour < 20)


def missing_boards(through, *, datasets=None, archive_dir=None):
    datasets = DATASETS if datasets is None else datasets
    archive_dir = ROOT / "data" if archive_dir is None else archive_dir
    missing = []
    first = through - timedelta(days=9)
    for operator, path in datasets.items():
        with path.open(newline="", encoding="utf-8-sig") as handle:
            rows = list(csv.DictReader(handle))
        counts = Counter(row["date"] for row in rows)
        duplicates = [day for day, count in counts.items() if count > 1]
        if duplicates:
            raise ValueError(f"{operator}: duplicate dates: {duplicates}")
        by_date = {row["date"]: row for row in rows}
        archive_path = archive_dir / f"{operator}-live.json"
        archive = json.loads(archive_path.read_text()) if archive_path.exists() else {}
        expected = {date.fromisoformat(day) for day in archive
                    if first.isoformat() <= day <= through.isoformat()}
        if is_draw_day(operator, through):
            expected.add(through)
        for day in sorted(expected):
            row = by_date.get(day.isoformat(), {})
            groups = [[value for key, value in row.items() if key.startswith(prefix) and value]
                      for prefix in ("prize_", "special_", "consol_")]
            if ([len(group) for group in groups] != [3, 10, 10] or
                    not all(re.fullmatch(r"[0-9]{4}", value)
                            for group in groups for value in group)):
                missing.append((operator, day.isoformat()))
    return missing


def run_refresh(now, *, magnum_update=None, other_refresh=None, check=None):
    through = result_cutoff(now)
    print(f"Actual MYT: {now.astimezone(MYT).isoformat(timespec='seconds')}; results through {through}")
    if magnum_update is None:
        def magnum_update(day):
            from update_magnum_beta import update
            return update(day)
    failures = []
    for label, update in (
        ("Magnum", lambda: magnum_update(through)),
        ("Grand Dragon / Sports Toto / Da Ma Cai", lambda: (other_refresh or refresh)(now)),
    ):
        try:
            update()
        except Exception as error:
            failures.append(label)
            print(f"::warning::{label} fetch failed: {error}")
    missing = (check or missing_boards)(through)
    for operator, day in missing:
        print(f"::error::{operator}: missing complete 3+10+10 board for {day}; retry required")
    print(f"Result refresh: {len(failures)} source failure(s), {len(missing)} missing board(s)")
    return not failures and not missing


if __name__ == "__main__":
    raise SystemExit(0 if run_refresh(datetime.now(timezone.utc)) else 1)
