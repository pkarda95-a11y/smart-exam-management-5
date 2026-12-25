
from django.contrib import admin

from .models import Faculty


@admin.register(Faculty)
class FacultyAdmin(admin.ModelAdmin):
    list_display = (
        "employee_id",
        "first_name",
        "last_name",
        "department",
        "designation",
        "email",
        "mobile",
        "is_active",
    )

    list_filter = (
        "department",
        "is_active",
    )

    search_fields = (
        "employee_id",
        "first_name",
        "last_name",
        "email",
        "mobile",
        "department__department_name",
        "user__username",
    )

    list_select_related = (
        "department",
        "user",
    )

    ordering = ("employee_id",)
