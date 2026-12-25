
from django.db import models
from students.models import Department, Semester


class Faculty(models.Model):
    employee_id = models.CharField(max_length=50, unique=True)
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100, blank=True)
    user = models.OneToOneField(
        "auth.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="faculty_record",
    )

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="faculty_members",
    )

    email = models.EmailField(blank=True)
    mobile = models.CharField(max_length=15, blank=True)
    designation = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.employee_id} - {self.first_name} {self.last_name}"


class Subject(models.Model):
    subject_code = models.CharField(max_length=30, unique=True)
    subject_name = models.CharField(max_length=150)

    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="subjects",
    )

    semester = models.ForeignKey(
        Semester,
        on_delete=models.PROTECT,
        related_name="subjects",
    )

    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.subject_code} - {self.subject_name}"


class FacultySubject(models.Model):
    faculty = models.ForeignKey(
        Faculty,
        on_delete=models.CASCADE,
        related_name="faculty_subjects",
    )

    subject = models.ForeignKey(
        Subject,
        on_delete=models.CASCADE,
        related_name="faculty_assignments",
    )

    academic_year = models.CharField(max_length=20)

    def __str__(self):
        return f"{self.faculty} - {self.subject}"
