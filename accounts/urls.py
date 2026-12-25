
from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    LoginAPIView,
    LinkStudentAccountAPIView,
    StudentRegistrationAPIView,
    VerifyStudentAccountLinkAPIView,
    VerifyStudentOTPAPIView,
)
from .coordinator_views import (
    DirectorCoordinatorAssignmentAPIView,
    DirectorManagedAccountAPIView,
)

urlpatterns = [
    path("login/", LoginAPIView.as_view(), name="login"),
    path("token/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path(
        "director/coordinator-assignment/",
        DirectorCoordinatorAssignmentAPIView.as_view(),
        name="director-coordinator-assignment",
    ),
    path(
        "director/accounts/",
        DirectorManagedAccountAPIView.as_view(),
        name="director-managed-account-create",
    ),
    path(
        "student/register/",
        StudentRegistrationAPIView.as_view(),
        name="student-register",
    ),
    path(
        "student/verify-otp/",
        VerifyStudentOTPAPIView.as_view(),
        name="student-verify-otp",
    ),
    path(
        "student/link-account/",
        LinkStudentAccountAPIView.as_view(),
        name="student-link-account",
    ),
    path(
        "student/verify-link-otp/",
        VerifyStudentAccountLinkAPIView.as_view(),
        name="student-verify-link-otp",
    ),
]
