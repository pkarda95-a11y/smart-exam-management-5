
from django.conf import settings
from django.db import models


class UserProfile(models.Model):

    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Admin"
        DIRECTOR = "DIRECTOR", "Director"
        EXAM_COORDINATOR = "EXAM_COORDINATOR", "Exam Coordinator"
        FACULTY = "FACULTY", "Faculty"
        RELIEVER = "RELIEVER", "Reliever"
        STUDENT = "STUDENT", "Student"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    role = models.CharField(
        max_length=30,
        choices=Role.choices,
    )

    mobile = models.CharField(
        max_length=15,
        blank=True,
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.username} - {self.role}"


class CoordinatorAssignment(models.Model):
    assignment_type = models.CharField(
        max_length=30,
        primary_key=True,
        choices=[
            ("EXAM_COORDINATOR", "Exam Coordinator"),
        ],
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="coordinator_assignments",
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="coordinator_assignments_made",
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.assignment_type}: {self.user.username}"


class StudentRegistrationOTP(models.Model):

    enrollment_number = models.CharField(max_length=50)

    username = models.CharField(max_length=150, blank=True)

    mobile = models.CharField(max_length=15)

    email = models.EmailField(blank=True, default="")

    otp = models.CharField(max_length=128)

    created_at = models.DateTimeField(auto_now_add=True)

    expires_at = models.DateTimeField()

    is_verified = models.BooleanField(default=False)

    attempts = models.PositiveSmallIntegerField(default=0)

    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.enrollment_number} - OTP"
