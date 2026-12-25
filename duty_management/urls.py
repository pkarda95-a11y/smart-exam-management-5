
from django.urls import path

from .views import (
    CoordinatorDashboardAPIView,
    CoordinatorDutyReportAPIView,
    CoordinatorDutyFeedbackAPIView,
    CoordinatorReplacementAPIView,
    FacultyAvailabilityAPIView,
    GenerateDutyAPIView,
    FreeFacultyAPIView,
    MyDutyScheduleAPIView,
    MyFreeFacultyAPIView,
    FacultyReportAPIView,
    EmergencyLeaveAPIView,
    ReplacementRequestAPIView,
    ReplacementInboxAPIView,
    ReplacementResponseAPIView,
    MyReportedDutiesAPIView,
    ReconcileDutyAllocationAPIView,
)


urlpatterns = [
    # Coordinator
    path(
        "dashboard/",
        CoordinatorDashboardAPIView.as_view(),
        name="coordinator-dashboard",
    ),
    path(
        "generate/",
        GenerateDutyAPIView.as_view(),
        name="generate-duty",
    ),
    path(
        "free-faculty/",
        FreeFacultyAPIView.as_view(),
        name="free-faculty",
    ),
    path(
        "coordinator/report/",
        CoordinatorDutyReportAPIView.as_view(),
        name="coordinator-duty-report",
    ),
    path(
        "coordinator/feedback/",
        CoordinatorDutyFeedbackAPIView.as_view(),
        name="coordinator-duty-feedback",
    ),
    path(
        "coordinator/reconcile-allocation/",
        ReconcileDutyAllocationAPIView.as_view(),
        name="coordinator-reconcile-duty-allocation",
    ),

    path(
        "coordinator/replacements/",
        CoordinatorReplacementAPIView.as_view(),
        name="coordinator-replacements",
    ),

    # Faculty timetable and profile report
    path(
        "my-schedule/",
        MyDutyScheduleAPIView.as_view(),
        name="my-duty-schedule",
    ),
    path(
        "report/",
        FacultyReportAPIView.as_view(),
        name="faculty-report",
    ),
    path(
        "reported/",
        MyReportedDutiesAPIView.as_view(),
        name="my-reported-duties",
    ),

    # Availability and emergency leave
    path(
        "availability/",
        FacultyAvailabilityAPIView.as_view(),
        name="faculty-availability",
    ),
    path(
        "emergency-leave/",
        EmergencyLeaveAPIView.as_view(),
        name="emergency-leave",
    ),

    # Replacement workflow
    path(
        "my-free-faculty/",
        MyFreeFacultyAPIView.as_view(),
        name="my-free-faculty",
    ),
    path(
        "replacement/",
        ReplacementRequestAPIView.as_view(),
        name="replacement-request",
    ),
    path(
        "replacement/inbox/",
        ReplacementInboxAPIView.as_view(),
        name="replacement-inbox",
    ),
    path(
        "replacement/respond/",
        ReplacementResponseAPIView.as_view(),
        name="replacement-response",
    ),
]
