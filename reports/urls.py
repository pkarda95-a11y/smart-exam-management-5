from django.urls import path

from .views import GenerateExamReportAPIView, ReportDraftAPIView


app_name = "reports"

urlpatterns = [
    path(
        "generate/",
        GenerateExamReportAPIView.as_view(),
        name="generate-exam-report",
    ),
    path(
        "drafts/",
        ReportDraftAPIView.as_view(),
        name="report-drafts",
    ),
]