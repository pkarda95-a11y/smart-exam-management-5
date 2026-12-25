from django.contrib import admin

from .models import (
    ExamSession,
    ExamTimetableEntry,
    ExamRoomAllocation,
    ExamDuty,
)


@admin.register(ExamSession)
class ExamSessionAdmin(admin.ModelAdmin):
    list_display = (
        "session_name",
        "academic_year",
        "start_date",
        "end_date",
        "is_active",
    )
    list_filter = (
        "academic_year",
        "is_active",
    )
    search_fields = (
        "session_name",
        "academic_year",
    )


@admin.register(ExamTimetableEntry)
class ExamTimetableEntryAdmin(admin.ModelAdmin):
    list_display = (
        "exam_session",
        "subject",
        "exam_date",
        "start_time",
        "end_time",
        "exam_type",
    )
    list_filter = (
        "exam_type",
        "exam_date",
        "exam_session",
    )
    search_fields = (
        "subject__subject_code",
        "subject__subject_name",
    )


@admin.register(ExamRoomAllocation)
class ExamRoomAllocationAdmin(admin.ModelAdmin):
    list_display = (
        "timetable_entry",
        "room",
        "student_count",
        "created_at",
    )
    list_filter = (
        "room",
    )
    search_fields = (
        "room__room_number",
    )


@admin.register(ExamDuty)
class ExamDutyAdmin(admin.ModelAdmin):
    list_display = (
        "timetable_entry",
        "faculty",
        "room",
        "duty_type",
        "created_at",
    )
    list_filter = (
        "duty_type",
        "room",
    )
    search_fields = (
        "faculty__employee_id",
        "faculty__first_name",
        "faculty__last_name",
        "room__room_number",
    )