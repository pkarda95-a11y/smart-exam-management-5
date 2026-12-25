from django.db import models
from students.models import Department
from faculty.models import Subject
from locations.models import Room


class ExamSession(models.Model):
    session_name = models.CharField(max_length=100)
    academic_year = models.CharField(max_length=20)
    start_date = models.DateField()
    end_date = models.DateField()

    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.session_name} - {self.academic_year}"


class ExamTimetableEntry(models.Model):
    EXAM_MODE_CHOICES = [
        ("WRITTEN", "Written Exam"),
        ("ONLINE", "Online Exam"),
    ]

    exam_session = models.ForeignKey(
        ExamSession,
        on_delete=models.CASCADE,
        related_name="timetable_entries"
    )

    subject = models.ForeignKey(
        Subject,
        on_delete=models.PROTECT,
        related_name="exam_entries"
    )

    exam_date = models.DateField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    reporting_time = models.TimeField(null=True, blank=True)
    faculty_reporting_time = models.TimeField(null=True, blank=True)

    exam_type = models.CharField(
        max_length=50,
        default="MSBTE"
    )
    exam_mode = models.CharField(
        max_length=20,
        choices=EXAM_MODE_CHOICES,
        default="WRITTEN",
    )
    reliever_required = models.BooleanField(
        null=True,
        blank=True,
        default=None,
    )

    def __str__(self):
        return f"{self.subject.subject_code} - {self.exam_date}"


class ExamRoomAllocation(models.Model):
    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        related_name="room_allocations"
    )

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name="exam_allocations"
    )

    student_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.timetable_entry} - {self.room.room_number}"


class ExamDuty(models.Model):
    timetable_entry = models.ForeignKey(
        ExamTimetableEntry,
        on_delete=models.CASCADE,
        related_name="duties"
    )

    faculty = models.ForeignKey(
        "faculty.Faculty",
        on_delete=models.PROTECT,
        related_name="exam_duties"
    )

    room = models.ForeignKey(
        Room,
        on_delete=models.PROTECT,
        related_name="exam_duties"
    )

    duty_type = models.CharField(
        max_length=50,
        default="RELIEVER"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.faculty} - {self.room.room_number}"