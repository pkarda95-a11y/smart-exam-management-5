
from django.urls import path

from .views import (
    DepartmentListAPIView,
    SemesterListAPIView,
    StudentDetailAPIView,
    StudentDashboardAPIView,
    StudentEnrollmentLookupAPIView,
    StudentExcelImportAPIView,
    StudentExcelTemplateAPIView,
    StudentListAPIView,
)

urlpatterns = [
    path(
        "departments/",
        DepartmentListAPIView.as_view(),
        name="department-list",
    ),
    path(
        "semesters/",
        SemesterListAPIView.as_view(),
        name="semester-list",
    ),
    path(
        "lookup/",
        StudentEnrollmentLookupAPIView.as_view(),
        name="student-enrollment-lookup",
    ),
    path(
        "me/",
        StudentDashboardAPIView.as_view(),
        name="student-dashboard",
    ),
    path(
        "import-excel/template/",
        StudentExcelTemplateAPIView.as_view(),
        name="student-import-excel-template",
    ),
    path(
        "import-excel/",
        StudentExcelImportAPIView.as_view(),
        name="student-import-excel",
    ),
    path(
        "<int:pk>/",
        StudentDetailAPIView.as_view(),
        name="student-detail",
    ),
    path(
        "",
        StudentListAPIView.as_view(),
        name="student-list",
    ),
]
