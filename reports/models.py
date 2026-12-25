from django.db import models
from django.conf import settings
from examinations.models import ExamTimetableEntry
from allocation.models import AllocationRun


class GeneratedReport(models.Model):
    REPORT_TYPES = [
        ("CLASSROOM", "Classroom Allocation"),
        ("FACULTY_DUTY", "Faculty / Reliever Duty"),
        ("BLOCK_WISE", "Block-wise"),
        ("DEPARTMENT_WISE", "Department-wise"),
        ("COMPLETE_EXAM", "Complete Exam Report"),
    ]

    FORMAT_CHOICES = [
        ("PDF", "PDF"),
        ("EXCEL", "Excel"),
    ]

    report_type = models.CharField(
        max_length=30,
        choices=REPORT_TYPES
    )

    file_format = models.CharField(
        max_length=10,
        choices=FORMAT_CHOICES
    )

    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reports"
    )

    allocation_run = models.ForeignKey(
        AllocationRun,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="reports"
    )

    file_path = models.CharField(
        max_length=500,
        blank=True
    )

    generated_at = models.DateTimeField(
        auto_now_add=True
    )

    def __str__(self):
        return f"{self.report_type} - {self.file_format}"


class ReportDraft(models.Model):
    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        related_name="report_drafts",
    )
    report_type = models.CharField(max_length=100)
    content = models.JSONField(default=dict)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="updated_report_drafts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("timetable_entry", "report_type"),
                name="unique_report_draft_per_timetable_and_type",
            )
        ]

    def __str__(self):
        return f"{self.report_type} draft for timetable {self.timetable_entry_id}"