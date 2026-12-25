from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    CampusViewSet,
    BlockViewSet,
    FloorViewSet,
    RoomViewSet,
)
from .import_views import LocationExcelAPIView


router = DefaultRouter()

router.register(
    "campuses",
    CampusViewSet,
    basename="campus"
)

router.register(
    "blocks",
    BlockViewSet,
    basename="block"
)

router.register(
    "floors",
    FloorViewSet,
    basename="floor"
)

router.register(
    "rooms",
    RoomViewSet,
    basename="room"
)


urlpatterns = [
    path(
        "excel/",
        LocationExcelAPIView.as_view(),
        name="location-excel",
    ),
    path("", include(router.urls)),
]