from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


HOS_LIMIT = 70.0
DAILY_DRIVING_LIMIT = 11.0
DRIVING_WINDOW_LIMIT = 14.0
BREAK_AFTER_HOURS = 8.0
BREAK_DURATION = 0.5
OFF_DUTY_RESET = 10.0
FUEL_STOP_MILES = 1000.0
FUEL_STOP_DURATION = 0.5
PICKUP_DROPOFF_DURATION = 1.0


@dataclass
class Segment:
    status: str
    hours: float
    note: str


def _segment(status: str, hours: float, note: str) -> Dict[str, float | str]:
    return {"status": status, "hours": round(hours, 2), "note": note}


def build_daily_logs(
    total_miles: float,
    route_drive_hours: float,
    current_cycle_used: float,
) -> Dict[str, object]:
    """Build a simplified 70/8 property-carrying schedule + daily log sheets."""
    if total_miles <= 0 or route_drive_hours <= 0:
        raise ValueError("Route data is invalid.")

    speed_mph = max(total_miles / route_drive_hours, 35.0)
    cycle_left = max(HOS_LIMIT - current_cycle_used, 0.0)
    miles_left = total_miles
    drive_left = route_drive_hours
    miles_until_fuel = FUEL_STOP_MILES
    did_pickup = False
    day_index = 1
    logs: List[Dict[str, object]] = []

    while miles_left > 0.01 and drive_left > 0.01 and cycle_left > 0.01:
        segments: List[Dict[str, object]] = []
        working_hours = 0.0
        driving_today = 0.0
        consecutive_driving = 0.0
        remarks: List[str] = []

        # Every new day starts after mandatory off-duty reset.
        off_duty_before = 6.0 if day_index == 1 else OFF_DUTY_RESET
        segments.append(_segment("off_duty", off_duty_before, "Off duty"))

        if not did_pickup:
            pickup = min(PICKUP_DROPOFF_DURATION, DRIVING_WINDOW_LIMIT - working_hours)
            segments.append(_segment("on_duty_not_driving", pickup, "Pickup and paperwork"))
            remarks.append("Pickup completed")
            working_hours += pickup
            cycle_left -= pickup
            did_pickup = True

        while drive_left > 0.01 and working_hours < DRIVING_WINDOW_LIMIT and driving_today < DAILY_DRIVING_LIMIT:
            drive_window_left = DRIVING_WINDOW_LIMIT - working_hours
            drive_limit_left = DAILY_DRIVING_LIMIT - driving_today
            max_without_break = BREAK_AFTER_HOURS - consecutive_driving
            if max_without_break <= 0:
                break_time = min(BREAK_DURATION, drive_window_left)
                if break_time <= 0:
                    break
                segments.append(_segment("on_duty_not_driving", break_time, "30-minute rest break"))
                remarks.append("30-minute break")
                working_hours += break_time
                cycle_left -= break_time
                consecutive_driving = 0.0
                continue

            possible_drive = min(drive_left, drive_window_left, drive_limit_left, max_without_break)
            if possible_drive <= 0:
                break

            # split driving for fuel stop boundaries
            while possible_drive > 0 and drive_left > 0:
                max_to_fuel_hours = miles_until_fuel / speed_mph
                drive_chunk = min(possible_drive, max_to_fuel_hours)
                if drive_chunk <= 0:
                    break

                chunk_miles = drive_chunk * speed_mph
                segments.append(_segment("driving", drive_chunk, "Driving"))
                working_hours += drive_chunk
                driving_today += drive_chunk
                consecutive_driving += drive_chunk
                drive_left -= drive_chunk
                miles_left -= chunk_miles
                miles_until_fuel -= chunk_miles
                possible_drive -= drive_chunk
                cycle_left -= drive_chunk

                if miles_until_fuel <= 0.01 and drive_left > 0.01:
                    fuel_time = min(FUEL_STOP_DURATION, DRIVING_WINDOW_LIMIT - working_hours)
                    if fuel_time <= 0:
                        break
                    segments.append(_segment("on_duty_not_driving", fuel_time, "Fuel stop"))
                    remarks.append("Fuel stop")
                    working_hours += fuel_time
                    cycle_left -= fuel_time
                    consecutive_driving = 0.0
                    miles_until_fuel = FUEL_STOP_MILES

            if cycle_left <= 0.01:
                break

        if drive_left <= 0.01:
            dropoff = min(PICKUP_DROPOFF_DURATION, 24.0 - working_hours - off_duty_before)
            if dropoff > 0:
                segments.append(_segment("on_duty_not_driving", dropoff, "Dropoff and paperwork"))
                remarks.append("Dropoff completed")
                working_hours += dropoff
                cycle_left -= dropoff

        total_used = sum(float(item["hours"]) for item in segments)
        if total_used < 24.0:
            segments.append(_segment("off_duty", 24.0 - total_used, "Off duty"))

        logs.append(
            {
                "day": day_index,
                "segments": segments,
                "totals": _summarize_totals(segments),
                "remarks": remarks,
                "cycle_used_end_of_day": round(HOS_LIMIT - cycle_left, 2),
                "remaining_cycle": round(max(cycle_left, 0.0), 2),
            }
        )
        day_index += 1

    return {
        "schedule": logs,
        "meta": {
            "total_distance_miles": round(total_miles, 2),
            "estimated_driving_hours": round(route_drive_hours, 2),
            "estimated_days": len(logs),
            "assumptions": [
                "Property-carrying driver",
                "70 hours / 8 days rule",
                "No adverse driving conditions",
                "Fuel stop at least every 1,000 miles",
                "1 hour each for pickup and drop-off",
            ],
        },
    }


def _summarize_totals(segments: List[Dict[str, object]]) -> Dict[str, float]:
    totals = {
        "off_duty": 0.0,
        "sleeper_berth": 0.0,
        "driving": 0.0,
        "on_duty_not_driving": 0.0,
    }
    for item in segments:
        totals[item["status"]] = totals.get(item["status"], 0.0) + float(item["hours"])
    return {k: round(v, 2) for k, v in totals.items()}
