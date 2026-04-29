from django.urls import path

from .views import HealthView, PlanTripView, RecentTripsView

urlpatterns = [
    path("health/", HealthView.as_view(), name="health"),
    path("plan-trip/", PlanTripView.as_view(), name="plan-trip"),
    path("trips/recent/", RecentTripsView.as_view(), name="recent-trips"),
]
