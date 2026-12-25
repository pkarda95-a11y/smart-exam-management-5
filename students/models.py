
from django.db import models


class Department(models.Model):
    department_code = models.CharField(max_length=20, unique=True)
    department_name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.department_code} - {self.department_name}"


class Semester(models.Model):
    semester_number = models.PositiveSmallIntegerField(unique=True)
    academic_year = models.CharField(max_length=20)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"Semester {self.semester_number} - {self.academic_year}"


class Student(models.Model):
    enrollment_number = models.CharField(max_length=50, unique=True)
    course_code = models.CharField(max_length=50, blank=True, default="")
    seat_number = models.CharField(max_length=50, blank=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    year_of_study = models.CharField(max_length=20, blank=True, default="")
    academic_year = models.CharField(max_length=20, blank=True, default="")
    division = models.CharField(max_length=30, blank=True)

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="students",
    )

    semester = models.ForeignKey(
        Semester,
        on_delete=models.PROTECT,
        related_name="students",
    )
    backlog_subjects = models.ManyToManyField(
        "faculty.Subject",
        related_name="backlog_students",
        blank=True,
    )
    appearing_subjects = models.ManyToManyField(
        "faculty.Subject",
        related_name="appearing_students",
        blank=True,
    )

    email = models.EmailField(blank=True)
    mobile = models.CharField(max_length=15, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return (
            f"{self.enrollment_number} - "
            f"{self.first_name} {self.last_name}"
        )
