from django.db import models
from django.conf import settings

from faculty.models import Faculty
from examinations.models import ExamTimetableEntry
from locations.models import Room


class FacultyAvailability(models.Model):
    STATUS_CHOICES = [
        ("AVAILABLE", "Available"),
        ("UNAVAILABLE", "Unavailable"),
    ]

    SESSION_CHOICES = [
        ("FULL_DAY", "Full Day"),
        ("MORNING", "Morning"),
        ("AFTERNOON", "Afternoon"),
    ]

    faculty = models.ForeignKey(
        Faculty,
        on_delete=models.CASCADE,
        related_name="availability_records"
    )

    date = models.DateField()

    session = models.CharField(
        max_length=20,
        choices=SESSION_CHOICES,
        default="FULL_DAY"
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="AVAILABLE"
    )

    reason = models.CharField(
        max_length=255,
        blank=True
    )

    unavailable_from = models.TimeField(null=True, blank=True)
    unavailable_until = models.TimeField(null=True, blank=True)

    is_emergency = models.BooleanField(
        default=False
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = ["date", "faculty_id"]


class DutyAssignment(models.Model):
    DUTY_CHOICES = [
        ("SUPERVISOR", "Supervisor"),
        ("RELIEVER", "Reliever"),
    ]

    STATUS_CHOICES = [
        ("ASSIGNED", "Assigned"),
        ("REPORTED", "Reported"),
        ("REPLACEMENT_PENDING", "Replacement Pending"),
        ("REPLACED", "Replaced"),
        ("CANCELLED", "Cancelled"),
    ]

    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        related_name="duty_assignments"
    )

    faculty = models.ForeignKey(
        Faculty,
        on_delete=models.PROTECT,
        related_name="duty_assignments"
    )

    duty_type = models.CharField(
        max_length=20,
        choices=DUTY_CHOICES
    )

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="duty_assignments"
    )

    status = models.CharField(
        max_length=30,
        choices=STATUS_CHOICES,
        default="ASSIGNED"
    )

    reported_at = models.DateTimeField(
        null=True,
        blank=True
    )

    ml_features = models.JSONField(default=dict, blank=True)

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    updated_at = models.DateTimeField(
        auto_now=True
    )

    class Meta:
        ordering = [
            "timetable_entry__exam_date",
            "timetable_entry__start_time",
            "duty_type",
        ]


class FacultyDutyFeedback(models.Model):
    assignment = models.OneToOneField(
        DutyAssignment,
        on_delete=models.CASCADE,
        related_name="ml_feedback",
    )
    rating = models.PositiveSmallIntegerField()
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="faculty_duty_feedback",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(rating__gte=1, rating__lte=5),
                name="valid_faculty_duty_feedback_rating",
            )
        ]


class ReplacementRequest(models.Model):
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("ACCEPTED", "Accepted"),
        ("DECLINED", "Declined"),
        ("CANCELLED", "Cancelled"),
    ]

    duty_assignment = models.ForeignKey(
        DutyAssignment,
        on_delete=models.CASCADE,
        related_name="replacement_requests"
    )

    requested_by = models.ForeignKey(
        Faculty,
        on_delete=models.PROTECT,
        related_name="replacement_requests_sent"
    )

    requested_to = models.ForeignKey(
        Faculty,
        on_delete=models.PROTECT,
        related_name="replacement_requests_received"
    )

    reason = models.TextField()

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING"
    )

    created_at = models.DateTimeField(
        auto_now_add=True
    )

    responded_at = models.DateTimeField(
        null=True,
        blank=True
    )

    class Meta:
        ordering = ["-created_at"]