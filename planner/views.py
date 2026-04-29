from __future__ import annotations

from typing import Dict

import requests
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from .hos import build_daily_logs
from .models import DailyLog, DailyLogSegment, RouteInstruction, TripPlan, TripStop


def geocode_location(query: str) -> Dict[str, object]:
    response = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": "spotter-assessment/1.0"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload:
        raise ValueError(f"Could not geocode location: {query}")
    item = payload[0]
    return {
        "name": item.get("display_name", query),
        "lat": float(item["lat"]),
        "lon": float(item["lon"]),
    }


def fetch_route(current: Dict[str, object], pickup: Dict[str, object], dropoff: Dict[str, object]) -> Dict[str, object]:
    coord_string = (
        f"{current['lon']},{current['lat']};"
        f"{pickup['lon']},{pickup['lat']};"
        f"{dropoff['lon']},{dropoff['lat']}"
    )
    response = requests.get(
        f"https://router.project-osrm.org/route/v1/driving/{coord_string}",
        params={"overview": "full", "geometries": "geojson", "steps": "true"},
        timeout=25,
    )
    response.raise_for_status()
    payload = response.json()
    routes = payload.get("routes", [])
    if not routes:
        raise ValueError("No route found for the supplied stops.")
    route = routes[0]
    return {
        "distance_miles": route["distance"] / 1609.34,
        "duration_hours": route["duration"] / 3600.0,
        "geometry": route["geometry"],
        "legs": route.get("legs", []),
    }


def flatten_instructions(legs):
    items = []
    for leg_index, leg in enumerate(legs):
        for step_index, step in enumerate(leg.get("steps", [])):
            maneuver = step.get("maneuver", {})
            modifier = maneuver.get("modifier", "")
            step_name = step.get("name", "")
            base = f"{maneuver.get('type', 'continue').replace('_', ' ').title()}"
            instruction = " ".join(part for part in [base, modifier, step_name] if part).strip()
            items.append(
                {
                    "leg_index": leg_index,
                    "step_index": step_index,
                    "instruction": instruction or "Continue on route",
                    "distance_miles": round(step.get("distance", 0) / 1609.34, 2),
                    "duration_minutes": round(step.get("duration", 0) / 60.0, 1),
                }
            )
    return items


# @transaction.atomic
# def persist_trip_plan(inputs, stops, route, logs, instructions):
#     # trip = TripPlan.objects.create(
#     #     current_location_input=inputs["current_location"],
#     #     pickup_location_input=inputs["pickup_location"],
#     #     dropoff_location_input=inputs["dropoff_location"],
#     #     current_cycle_used=inputs["current_cycle_used"],
#     #     route_distance_miles=logs["meta"]["total_distance_miles"],
#     #     route_duration_hours=logs["meta"]["estimated_driving_hours"],
#     #     route_geometry=route["geometry"],
#     #     assumptions=logs["meta"]["assumptions"],
#     # )

#     # TripStop.objects.bulk_create(
#     #     [
#     #         TripStop(trip=trip, stop_type="current", **stops["current"]),
#     #         TripStop(trip=trip, stop_type="pickup", **stops["pickup"]),
#     #         TripStop(trip=trip, stop_type="dropoff", **stops["dropoff"]),
#     #     ]
#     # )

#     # RouteInstruction.objects.bulk_create([RouteInstruction(trip=trip, **item) for item in instructions])

#     # for day_data in logs["schedule"]:
#     #     daily_log = DailyLog.objects.create(
#     #         trip=trip,
#     #         day_number=day_data["day"],
#     #         remarks=day_data["remarks"],
#     #         totals=day_data["totals"],
#     #         cycle_used_end_of_day=day_data["cycle_used_end_of_day"],
#     #         remaining_cycle=day_data["remaining_cycle"],
#     #     )
#     #     DailyLogSegment.objects.bulk_create(
#     #         [
#     #             DailyLogSegment(
#     #                 daily_log=daily_log,
#     #                 sort_order=index,
#     #                 status=segment["status"],
#     #                 hours=segment["hours"],
#     #                 note=segment["note"],
#     #             )
#     #             for index, segment in enumerate(day_data["segments"])
#     #         ]
#     #     )

#     return trip


class HealthView(APIView):
    def get(self, request):
        return Response({"ok": True})


class PlanTripView(APIView):
    def post(self, request):
        required = ["current_location", "pickup_location", "dropoff_location", "current_cycle_used"]
        missing = [key for key in required if key not in request.data]
        if missing:
            return Response(
                {"error": f"Missing fields: {', '.join(missing)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            cycle_used = float(request.data["current_cycle_used"])
            if cycle_used < 0 or cycle_used > 70:
                raise ValueError("Cycle used must be between 0 and 70.")

            current = geocode_location(request.data["current_location"])
            pickup = geocode_location(request.data["pickup_location"])
            dropoff = geocode_location(request.data["dropoff_location"])
            route = fetch_route(current, pickup, dropoff)
            logs = build_daily_logs(route["distance_miles"], route["duration_hours"], cycle_used)
            instructions = flatten_instructions(route["legs"])
            inputs = {
                "current_location": request.data["current_location"],
                "pickup_location": request.data["pickup_location"],
                "dropoff_location": request.data["dropoff_location"],
                "current_cycle_used": cycle_used,
            }
            # trip = persist_trip_plan(
            #     inputs=inputs,
            #     stops={"current": current, "pickup": pickup, "dropoff": dropoff},
            #     route=route,
            #     logs=logs,
            #     instructions=instructions,
            # )
        except (requests.RequestException, ValueError) as exc:
            return Response({"error": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "trip_id": trip.id,
                "inputs": inputs,
                "stops": {
                    "current": current,
                    "pickup": pickup,
                    "dropoff": dropoff,
                },
                "route": route,
                "instructions": instructions,
                "logs": logs,
            }
        )


class RecentTripsView(APIView):
    def get(self, request):
        rows = (
            TripPlan.objects.only(
                "id",
                "created_at",
                "current_location_input",
                "pickup_location_input",
                "dropoff_location_input",
                "current_cycle_used",
                "route_distance_miles",
                "route_duration_hours",
            )
            .order_by("-id")[:10]
        )
        data = []
        for trip in rows:
            stops = {item.stop_type: {"name": item.name, "lat": item.lat, "lon": item.lon} for item in trip.stops.all()}
            data.append(
                {
                    "id": trip.id,
                    "created_at": trip.created_at.isoformat(),
                    "inputs": {
                        "current_location": trip.current_location_input,
                        "pickup_location": trip.pickup_location_input,
                        "dropoff_location": trip.dropoff_location_input,
                        "current_cycle_used": trip.current_cycle_used,
                    },
                    "route_summary": {
                        "distance_miles": round(trip.route_distance_miles, 2),
                        "duration_hours": round(trip.route_duration_hours, 2),
                    },
                    "stops": stops,
                }
            )
        return Response({"results": data})
