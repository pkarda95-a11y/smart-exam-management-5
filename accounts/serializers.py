
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from rest_framework import serializers

from students.models import Student
from .models import StudentRegistrationOTP, UserProfile


# =========================================================
# LOGIN
# =========================================================

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(
        max_length=150,
        trim_whitespace=True
    )
    password = serializers.CharField(
        write_only=True,
        trim_whitespace=False
    )

    def validate(self, data):
        username = data["username"].strip()
        password = data["password"]

        user = authenticate(
            username=username,
            password=password
        )

        if user is None:
            raise serializers.ValidationError(
                "Invalid username or password."
            )

        if not user.is_active:
            raise serializers.ValidationError(
                "This account is inactive."
            )

        try:
            profile = user.profile
        except UserProfile.DoesNotExist:
            raise serializers.ValidationError(
                "User role is not configured."
            )

        if not profile.is_active:
            raise serializers.ValidationError(
                "This account is not activated."
            )

        data["user"] = user
        data["profile"] = profile
        return data


# =========================================================
# EXAM COORDINATOR CREATE
# =========================================================

class ExamCoordinatorCreateSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(
        write_only=True,
        min_length=8
    )
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True
    )
    email = serializers.EmailField(
        required=False,
        allow_blank=True
    )
    mobile = serializers.CharField(max_length=15)

    def validate_username(self, value):
        value = value.strip()

        if User.objects.filter(username=value).exists():
            raise serializers.ValidationError(
                "Username already exists."
            )

        return value

    def validate_mobile(self, value):
        value = value.strip()

        if not value.isdigit() or len(value) != 10:
            raise serializers.ValidationError(
                "Mobile number must contain exactly 10 digits."
            )

        return value

    def create(self, validated_data):
        from .models import UserProfile

        user = User.objects.create_user(
            username=validated_data["username"],
            password=validated_data["password"],
            first_name=validated_data["first_name"],
            last_name=validated_data.get("last_name", ""),
            email=validated_data.get("email", "")
        )

        UserProfile.objects.create(
            user=user,
            role="EXAM_COORDINATOR",
            mobile=validated_data["mobile"],
            is_active=True
        )

        return user


class DirectorManagedAccountCreateSerializer(serializers.Serializer):
    ROLE_CHOICES = (
        (UserProfile.Role.ADMIN, "Admin"),
        (UserProfile.Role.EXAM_COORDINATOR, "Exam Coordinator"),
    )

    username = serializers.CharField(max_length=150)
    password = serializers.CharField(
        write_only=True,
        trim_whitespace=False,
        min_length=8,
    )
    role = serializers.ChoiceField(choices=ROLE_CHOICES)
    first_name = serializers.CharField(max_length=100)
    last_name = serializers.CharField(
        max_length=100,
        required=False,
        allow_blank=True,
    )
    email = serializers.EmailField(required=False, allow_blank=True)
    mobile = serializers.CharField(
        max_length=15,
        required=False,
        allow_blank=True,
    )

    def validate_username(self, value):
        value = value.strip()
        if User.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("Username already exists.")
        return value

    def validate_first_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("First name is required.")
        return value

    def validate_mobile(self, value):
        value = value.strip()
        if value and (not value.isdigit() or len(value) != 10):
            raise serializers.ValidationError(
                "Mobile number must contain exactly 10 digits."
            )
        return value

    def validate(self, attrs):
        password_user = User(
            username=attrs["username"],
            first_name=attrs["first_name"],
            last_name=attrs.get("last_name", ""),
            email=attrs.get("email", ""),
        )
        try:
            validate_password(attrs["password"], user=password_user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(
                {"password": exc.messages}
            ) from exc
        return attrs

    def create(self, validated_data):
        password = validated_data.pop("password")
        role = validated_data.pop("role")
        mobile = validated_data.pop("mobile", "")
        user = User.objects.create_user(
            password=password,
            **validated_data,
        )
        UserProfile.objects.create(
            user=user,
            role=role,
            mobile=mobile,
            is_active=True,
        )
        return user


# =========================================================
# STUDENT REGISTRATION
# =========================================================

class StudentRegistrationSerializer(serializers.Serializer):
    enrollment_number = serializers.RegexField(
        regex=r"^\d+$",
        max_length=50,
        error_messages={"invalid": "Enrollment number must contain digits only."},
    )
    username = serializers.CharField(
        max_length=150,
        trim_whitespace=True,
        required=False,
        allow_blank=True,
    )
    mobile = serializers.CharField(
        max_length=15,
        required=False,
        allow_blank=True,
    )
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True,
        min_length=6
    )
    confirm_password = serializers.CharField(
        write_only=True
    )

    def validate(self, data):
        enrollment_number = data["enrollment_number"].strip()
        username = data.get("username", "").strip() or enrollment_number
        mobile = data.get("mobile", "").strip()
        email = data.get("email", "").strip()

        if data["password"] != data["confirm_password"]:
            raise serializers.ValidationError({
                "confirm_password": "Passwords do not match."
            })

        password = data["password"]
        if (
            not any(character.isupper() for character in password)
            or not any(character.isdigit() for character in password)
            or not any(not character.isalnum() for character in password)
        ):
            raise serializers.ValidationError({
                "password": (
                    "Password must include an uppercase letter, "
                    "a number, and a symbol."
                )
            })

        student = Student.objects.filter(
            enrollment_number=enrollment_number,
            is_active=True
        ).first()

        if not student:
            raise serializers.ValidationError({
                "enrollment_number":
                    "Student enrollment number not found."
            })

        existing_user = User.objects.filter(
            username__iexact=username
        ).first()
        if existing_user:
            pending_registration = StudentRegistrationOTP.objects.filter(
                enrollment_number=student.enrollment_number,
                is_verified=False,
            ).filter(
                username__iexact=username
            ).exists()
            legacy_pending_registration = (
                StudentRegistrationOTP.objects.filter(
                    enrollment_number=student.enrollment_number,
                    username="",
                    is_verified=False,
                ).exists()
                and username.casefold()
                == student.enrollment_number.casefold()
            )
            try:
                is_inactive_student = (
                    not existing_user.is_active
                    and existing_user.profile.role == "STUDENT"
                    and not existing_user.profile.is_active
                )
            except UserProfile.DoesNotExist:
                is_inactive_student = False

            if not (
                is_inactive_student
                and (
                    pending_registration
                    or legacy_pending_registration
                )
            ):
                raise serializers.ValidationError({
                    "username":
                        "This username is already taken. Choose another."
                })

        if not email:
            raise serializers.ValidationError({
                "email": "Enter an email address to receive your OTP."
            })

        data["student"] = student
        data["username"] = username
        data["mobile"] = mobile or student.mobile.strip()
        return data


# =========================================================
# STUDENT OTP VERIFICATION
# =========================================================

class VerifyStudentOTPSerializer(serializers.Serializer):
    enrollment_number = serializers.RegexField(
        regex=r"^\d+$",
        max_length=50,
        error_messages={"invalid": "Enrollment number must contain digits only."},
    )
    otp = serializers.CharField(max_length=6, min_length=6)

    def validate(self, data):
        import hashlib

        enrollment_number = data["enrollment_number"].strip()
        otp_value = data["otp"].strip()

        registration = (
            StudentRegistrationOTP.objects
            .filter(
                enrollment_number=enrollment_number,
                is_verified=False
            )
            .order_by("-created_at")
            .first()
        )

        if not registration:
            raise serializers.ValidationError(
                "No active OTP found. Please register again."
            )

        if timezone.now() > registration.expires_at:
            raise serializers.ValidationError(
                "OTP has expired. Please register again."
            )

        if registration.attempts >= 5:
            raise serializers.ValidationError(
                "Too many incorrect attempts."
            )

        if not registration.otp.startswith("sha256$"):
            raise serializers.ValidationError(
                "Invalid OTP record."
            )

        hashed_otp = (
            "sha256$" +
            hashlib.sha256(otp_value.encode()).hexdigest()
        )

        if hashed_otp != registration.otp:
            registration.attempts += 1
            registration.save(update_fields=["attempts"])

            raise serializers.ValidationError("Invalid OTP.")

        data["registration"] = registration
        return data


# Import used by LoginSerializer
from .models import UserProfile
