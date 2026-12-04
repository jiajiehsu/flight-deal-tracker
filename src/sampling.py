"""Sampling helpers for full-year date coverage and duration rotation."""

from __future__ import annotations

from datetime import date, timedelta


def generate_sample_dates(
    today: date,
    min_days_ahead: int,
    horizon_days: int,
    sample_step_days: int,
    run_slot_index: int = 0,
) -> list[date]:
    """Generate evenly spaced departure dates across the full horizon with rotating offset."""
    if sample_step_days < 1:
        raise ValueError("sample_step_days must be >= 1")
    if horizon_days <= min_days_ahead:
        return []

    offset = run_slot_index % sample_step_days
    start_day = today + timedelta(days=min_days_ahead + offset)
    end_day = today + timedelta(days=horizon_days)

    dates: list[date] = []
    cur = start_day
    while cur <= end_day:
        dates.append(cur)
        cur += timedelta(days=sample_step_days)
    return dates


def select_durations_for_run(
    trip_durations: list[int],
    durations_per_run: int,
    run_slot_index: int = 0,
) -> list[int]:
    """Select a subset of trip durations rotating across runs."""
    if not trip_durations:
        return []
    if durations_per_run >= len(trip_durations):
        return list(trip_durations)

    count = max(1, durations_per_run)
    start_idx = (run_slot_index * count) % len(trip_durations)
    selected: list[int] = []
    for i in range(count):
        selected.append(trip_durations[(start_idx + i) % len(trip_durations)])
    return selected


def generate_calendar_windows(
    today: date,
    min_days_ahead: int,
    horizon_days: int,
    window_days: int = 60,
) -> list[tuple[date, date]]:
    """Split the search horizon into inclusive (start_date, end_date) chunks."""
    if window_days < 1:
        raise ValueError("window_days must be >= 1")
    if horizon_days <= min_days_ahead:
        return []

    windows: list[tuple[date, date]] = []
    cur_start = today + timedelta(days=min_days_ahead)
    final_end = today + timedelta(days=horizon_days)
    while cur_start <= final_end:
        cur_end = min(final_end, cur_start + timedelta(days=window_days - 1))
        windows.append((cur_start, cur_end))
        cur_start = cur_end + timedelta(days=1)
    return windows
