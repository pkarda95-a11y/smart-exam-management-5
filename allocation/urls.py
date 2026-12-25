
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AllocationRunViewSet,
    StudentSeatAllocationViewSet,
    generate_duty,
)

router = DefaultRouter()

router.register(
    "runs",
    AllocationRunViewSet,
    basename="allocation-run",
)

router.register(
    "student-seats",
    StudentSeatAllocationViewSet,
    basename="student-seat-allocation",
)

urlpatterns = [
    path("", include(router.urls)),
    path("generate-duty/", generate_duty, name="generate-duty"),
]
