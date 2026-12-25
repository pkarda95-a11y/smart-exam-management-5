from datetime import timedelta

from duty_management.models import DutyAssignment
from django.db.models import Count


class FacultyFeatureEngine:

    def __init__(self, faculty, timetable_entry):
        self.faculty = faculty
        self.timetable_entry = timetable_entry

    def total_duties(self):
        return DutyAssignment.objects.filter(
            faculty=self.faculty
        ).exclude(
            status="CANCELLED"
        ).count()

    def completed_duties(self):
        return DutyAssignment.objects.filter(
            faculty=self.faculty,
            status__in=["REPORTED", "REPLACED"]
        ).count()

    def recent_duties(self, days=30):

        start_date = self.timetable_entry.exam_date - timedelta(
            days=days
        )

        return DutyAssignment.objects.filter(
            faculty=self.faculty,
            timetable_entry__exam_date__gte=start_date,
            timetable_entry__exam_date__lt=self.timetable_entry.exam_date,
        ).exclude(
            status="CANCELLED"
        ).count()

    def morning_duties(self):

        return DutyAssignment.objects.filter(
            faculty=self.faculty,
            timetable_entry__start_time__lt="12:00:00",
        ).exclude(
            status="CANCELLED"
        ).count()

    def afternoon_duties(self):

        return DutyAssignment.objects.filter(
            faculty=self.faculty,
            timetable_entry__start_time__gte="12:00:00",
        ).exclude(
            status="CANCELLED"
        ).count()

    def get_features(self):

        return {
            "total_duties": self.total_duties(),
            "completed_duties": self.completed_duties(),
            "recent_duties": self.recent_duties(),
            "morning_duties": self.morning_duties(),
            "afternoon_duties": self.afternoon_duties(),
        }