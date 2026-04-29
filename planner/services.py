from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import requests

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
AVERAGE_SPEED_MPH = 50.0
MAX_DRIVING_HOURS_PER_SHIFT = 11.0
MAX_ON_DUTY_WINDOW_HOURS = 14.0
MANDATORY_BREAK_AFTER_DRIVE_HOURS = 8.0
MANDATORY_BREAK_HOURS = 0.5
RESET_OFF_DUTY_HOURS = 10.0
FUEL_EVERY_MILES = 1000.0
FUEL_STOP_HOURS = 0.5
MAX_CYCLE_HOURS = 70.0


class PlanningError(Exception):
    pass


@dataclass
class Task:
    kind: str
    hours: float
    label: str
    miles: float = 0.0


@dataclass
class Segment:
    start: float
    end: float
    status: str
    label: str

    @property
    def duration(self) -> float:
        return self.end - self.start


def _round_hours(value: float) -> float:
    return round(value, 2)


def geocode_location(query: str) -> dict[str, Any]:
    response = requests.get(
        NOMINATIM_URL,
        params={"q": query, "format": "jsonv2", "limit": 1},
        headers={"User-Agent": "hos-assessment-app/1.0"},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json()
    if not data:
        raise PlanningError(f"Could not geocode location: {query}")

    result = data[0]
    return {
        "name": result.get("display_name", query),
        "lat": float(result["lat"]),
        "lon": float(result["lon"]),
    }


def fetch_route(current: dict[str, Any], pickup: dict[str, Any], dropoff: dict[str, Any]) -> dict[str, Any]:
    coords = f"{current['lon']},{current['lat']};{pickup['lon']},{pickup['lat']};{dropoff['lon']},{dropoff['lat']}"
    response = requests.get(
        f"{OSRM_URL}/{coords}",
        params={"overview": "full", "geometries": "geojson", "steps": "false"},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    routes = payload.get("routes", [])
    if not routes:
        raise PlanningError("No route found for the provided locations.")

    route = routes[0]
    legs = route.get("legs", [])
    if len(legs) < 2:
        raise PlanningError("Route does not include required pickup and dropoff legs.")

    return {
        "distance_miles_total": route["distance"] / 1609.344,
        "duration_hours_total": route["duration"] / 3600,
        "geometry": route["geometry"]["coordinates"],
        "legs": [
            {
                "distance_miles": leg["distance"] / 1609.344,
                "duration_hours": leg["duration"] / 3600,
            }
            for leg in legs
        ],
    }


def _split_segment_across_days(segment: Segment, day_start: float, day_end: float) -> list[dict[str, Any]]:
    overlap_start = max(segment.start, day_start)
    overlap_end = min(segment.end, day_end)
    if overlap_end <= overlap_start:
        return []
    return [
        {
            "start_hour": _round_hours(overlap_start - day_start),
            "end_hour": _round_hours(overlap_end - day_start),
            "status": segment.status,
            "label": segment.label,
        }
    ]


def build_trip_plan(
    current_cycle_used_hours: float,
    route_info: dict[str, Any],
    start_datetime: datetime | None = None,
) -> dict[str, Any]:
    if current_cycle_used_hours < 0:
        raise PlanningError("Current cycle used hours cannot be negative.")
    if current_cycle_used_hours >= MAX_CYCLE_HOURS:
        raise PlanningError("Current cycle hours already exceed or equal 70 hours.")

    legs = route_info["legs"]
    leg1_miles = legs[0]["distance_miles"]
    leg2_miles = legs[1]["distance_miles"]

    tasks: list[Task] = [
        Task(kind="driving", hours=leg1_miles / AVERAGE_SPEED_MPH, label="Drive to pickup", miles=leg1_miles),
        Task(kind="on_duty", hours=1.0, label="Pickup loading/dispatch"),
        Task(kind="driving", hours=leg2_miles / AVERAGE_SPEED_MPH, label="Drive to dropoff", miles=leg2_miles),
        Task(kind="on_duty", hours=1.0, label="Dropoff and paperwork"),
    ]

    time_pointer = 6.0
    day_driving = 0.0
    day_on_duty = 0.0
    driving_since_break = 0.0
    cycle_used = current_cycle_used_hours
    miles_since_fuel = 0.0

    segments: list[Segment] = []
    stops: list[dict[str, Any]] = []
    warnings: list[str] = []

    def add_segment(status: str, duration_hours: float, label: str) -> None:
        nonlocal time_pointer
        if duration_hours <= 0:
            return
        segment = Segment(
            start=_round_hours(time_pointer),
            end=_round_hours(time_pointer + duration_hours),
            status=status,
            label=label,
        )
        segments.append(segment)
        time_pointer = _round_hours(time_pointer + duration_hours)

    def take_shift_reset() -> None:
        nonlocal day_driving, day_on_duty, driving_since_break
        add_segment("off_duty", RESET_OFF_DUTY_HOURS, "10-hour reset")
        day_driving = 0.0
        day_on_duty = 0.0
        driving_since_break = 0.0

    for task in tasks:
        remaining_hours = task.hours
        remaining_miles = task.miles
        while remaining_hours > 0.001:
            if task.kind == "driving":
                max_by_daily = MAX_DRIVING_HOURS_PER_SHIFT - day_driving
                max_by_window = MAX_ON_DUTY_WINDOW_HOURS - day_on_duty
                max_by_break = MANDATORY_BREAK_AFTER_DRIVE_HOURS - driving_since_break
                max_by_cycle = MAX_CYCLE_HOURS - cycle_used
                max_by_fuel = (FUEL_EVERY_MILES - miles_since_fuel) / AVERAGE_SPEED_MPH

                if max_by_cycle <= 0:
                    warnings.append("70-hour cycle limit reached before trip completion.")
                    break
                if max_by_break <= 0.001:
                    add_segment("on_duty_not_driving", MANDATORY_BREAK_HOURS, "30-minute break")
                    day_on_duty += MANDATORY_BREAK_HOURS
                    cycle_used += MANDATORY_BREAK_HOURS
                    driving_since_break = 0.0
                    stops.append({"type": "break", "at_trip_hour": _round_hours(time_pointer)})
                    continue
                if max_by_fuel <= 0.001:
                    add_segment("on_duty_not_driving", FUEL_STOP_HOURS, "Fuel stop")
                    day_on_duty += FUEL_STOP_HOURS
                    cycle_used += FUEL_STOP_HOURS
                    miles_since_fuel = 0.0
                    stops.append({"type": "fuel", "at_trip_hour": _round_hours(time_pointer)})
                    continue
                if max_by_daily <= 0.001 or max_by_window <= 0.001:
                    take_shift_reset()
                    continue

                chunk_hours = min(
                    remaining_hours,
                    max_by_daily,
                    max_by_window,
                    max_by_break,
                    max_by_cycle,
                    max_by_fuel,
                )
                chunk_hours = max(chunk_hours, 0.0)
                if chunk_hours <= 0.001:
                    break

                add_segment("driving", chunk_hours, task.label)
                chunk_miles = chunk_hours * AVERAGE_SPEED_MPH
                remaining_hours -= chunk_hours
                remaining_miles = max(remaining_miles - chunk_miles, 0.0)
                day_driving += chunk_hours
                day_on_duty += chunk_hours
                driving_since_break += chunk_hours
                cycle_used += chunk_hours
                miles_since_fuel += chunk_miles
            else:
                max_by_window = MAX_ON_DUTY_WINDOW_HOURS - day_on_duty
                max_by_cycle = MAX_CYCLE_HOURS - cycle_used
                if max_by_window <= 0.001 or max_by_cycle <= 0.001:
                    if max_by_cycle <= 0.001:
                        warnings.append("70-hour cycle limit reached before trip completion.")
                        break
                    take_shift_reset()
                    continue

                chunk_hours = min(remaining_hours, max_by_window, max_by_cycle)
                add_segment("on_duty_not_driving", chunk_hours, task.label)
                remaining_hours -= chunk_hours
                day_on_duty += chunk_hours
                cycle_used += chunk_hours
                stops.append({"type": "duty", "label": task.label, "at_trip_hour": _round_hours(time_pointer)})

    total_trip_hours = _round_hours(time_pointer - 6.0)
    day_count = int((time_pointer // 24.0) + 1)
    base_dt = start_datetime or datetime.utcnow().replace(hour=6, minute=0, second=0, microsecond=0)

    sheets: list[dict[str, Any]] = []
    for day_index in range(day_count):
        day_start = day_index * 24.0
        day_end = day_start + 24.0
        day_segments: list[dict[str, Any]] = []
        totals = {
            "off_duty": 0.0,
            "sleeper_berth": 0.0,
            "driving": 0.0,
            "on_duty_not_driving": 0.0,
        }
        for segment in segments:
            splits = _split_segment_across_days(segment, day_start, day_end)
            for split in splits:
                day_segments.append(split)
                totals[split["status"]] = _round_hours(
                    totals.get(split["status"], 0.0) + (split["end_hour"] - split["start_hour"])
                )

        sheets.append(
            {
                "day": day_index + 1,
                "date": (base_dt + timedelta(days=day_index)).strftime("%Y-%m-%d"),
                "segments": day_segments,
                "totals": totals,
            }
        )

    return {
        "summary": {
            "distance_miles_total": _round_hours(route_info["distance_miles_total"]),
            "driving_hours_model_total": _round_hours((leg1_miles + leg2_miles) / AVERAGE_SPEED_MPH),
            "route_duration_hours_api": _round_hours(route_info["duration_hours_total"]),
            "trip_hours_with_hos": total_trip_hours,
            "estimated_days": day_count,
            "remaining_cycle_hours": _round_hours(MAX_CYCLE_HOURS - cycle_used),
        },
        "stops": stops,
        "log_sheets": sheets,
        "warnings": list(dict.fromkeys(warnings)),
    }
