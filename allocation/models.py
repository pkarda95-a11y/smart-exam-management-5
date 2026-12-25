from django.db import models
from students.models import Student
from examinations.models import ExamTimetableEntry
from locations.models import Room
from .seating import SEAT_LAYOUT_CHOICES


class AllocationRun(models.Model):
    STATUS_CHOICES = [
        ("PENDING", "Pending"),
        ("RUNNING", "Running"),
        ("COMPLETED", "Completed"),
        ("FAILED", "Failed"),
        ("SUPERSEDED", "Superseded"),
    ]
    name = models.CharField(max_length=150)
    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        related_name="allocation_runs"
    )

    algorithm = models.CharField(
        max_length=100,
        default="Hybrid ML + Constraints"
    )
    seat_layout = models.CharField(
        max_length=20,
        choices=SEAT_LAYOUT_CHOICES,
        default="STRAIGHT",
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="PENDING"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.name} - {self.status}"


class StudentSeatAllocation(models.Model):
    allocation_run = models.ForeignKey(
        AllocationRun,
        on_delete=models.CASCADE,
        related_name="seat_allocations"
    )

    student = models.ForeignKey(
        Student,
        on_delete=models.PROTECT,
        related_name="seat_allocations"
    )

    official_seat_number = models.CharField(
        max_length=50,
        blank=True,
    )

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name="student_seat_allocations"
    )

    seat_number = models.CharField(max_length=50)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [
            ("allocation_run", "student"),
            ("allocation_run", "room", "seat_number"),
        ]

    def __str__(self):
        return f"{self.student} - {self.room.room_number} - Seat {self.seat_number}"