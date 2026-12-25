from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ExamSessionViewSet,
    ExamTimetableEntryViewSet,
    ExamRoomAllocationViewSet,
    ExamDutyViewSet,
)
from .import_views import TimetableExcelImportAPIView

router = DefaultRouter()

router.register(
    "sessions",
    ExamSessionViewSet,
    basename="exam-session"
)

router.register(
    "timetable",
    ExamTimetableEntryViewSet,
    basename="exam-timetable"
)

router.register(
    "room-allocations",
    ExamRoomAllocationViewSet,
    basename="exam-room-allocation"
)

router.register(
    "duties",
    ExamDutyViewSet,
    basename="exam-duty"
)

urlpatterns = [
    path(
        "timetable/import-excel/",
        TimetableExcelImportAPIView.as_view(),
        name="timetable-import-excel",
    ),
    path("", include(router.urls)),
]