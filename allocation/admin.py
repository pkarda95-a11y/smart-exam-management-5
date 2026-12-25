from django.contrib import admin

from .models import AllocationRun, StudentSeatAllocation


@admin.register(AllocationRun)
class AllocationRunAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "timetable_entry",
        "algorithm",
        "status",
        "created_at",
        "completed_at",
    )

    list_filter = (
        "algorithm",
        "status",
        "created_at",
    )

    search_fields = (
        "name",
        "timetable_entry__subject__subject_code",
        "timetable_entry__subject__subject_name",
    )


@admin.register(StudentSeatAllocation)
class StudentSeatAllocationAdmin(admin.ModelAdmin):
    list_display = (
        "allocation_run",
        "student",
        "room",
        "seat_number",
        "created_at",
    )

    list_filter = (
        "room",
        "allocation_run",
    )

    search_fields = (
        "student__enrollment_number",
        "student__first_name",
        "student__last_name",
        "room__room_number",
        "room__location_code",
    )