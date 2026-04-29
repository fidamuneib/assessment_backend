from django.db import models


class TripPlan(models.Model):
    current_location_input = models.CharField(max_length=255)
    pickup_location_input = models.CharField(max_length=255)
    dropoff_location_input = models.CharField(max_length=255)
    current_cycle_used = models.FloatField()
    route_distance_miles = models.FloatField()
    route_duration_hours = models.FloatField()
    route_geometry = models.JSONField()
    assumptions = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class TripStop(models.Model):
    STOP_TYPES = (
        ("current", "Current"),
        ("pickup", "Pickup"),
        ("dropoff", "Dropoff"),
    )
    trip = models.ForeignKey(TripPlan, on_delete=models.CASCADE, related_name="stops")
    stop_type = models.CharField(max_length=20, choices=STOP_TYPES)
    name = models.CharField(max_length=512)
    lat = models.FloatField()
    lon = models.FloatField()


class RouteInstruction(models.Model):
    trip = models.ForeignKey(TripPlan, on_delete=models.CASCADE, related_name="instructions")
    leg_index = models.PositiveIntegerField()
    step_index = models.PositiveIntegerField()
    instruction = models.TextField()
    distance_miles = models.FloatField(default=0)
    duration_minutes = models.FloatField(default=0)

    class Meta:
        ordering = ["leg_index", "step_index"]


class DailyLog(models.Model):
    trip = models.ForeignKey(TripPlan, on_delete=models.CASCADE, related_name="daily_logs")
    day_number = models.PositiveIntegerField()
    remarks = models.JSONField(default=list)
    totals = models.JSONField(default=dict)
    cycle_used_end_of_day = models.FloatField(default=0)
    remaining_cycle = models.FloatField(default=0)

    class Meta:
        ordering = ["day_number"]


class DailyLogSegment(models.Model):
    daily_log = models.ForeignKey(DailyLog, on_delete=models.CASCADE, related_name="segments")
    sort_order = models.PositiveIntegerField()
    status = models.CharField(max_length=32)
    hours = models.FloatField()
    note = models.CharField(max_length=255)

    class Meta:
        ordering = ["sort_order"]
