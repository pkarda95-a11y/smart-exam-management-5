
import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from .models import StudentRegistrationOTP, UserProfile
from .serializers import (
    LoginSerializer,
    StudentRegistrationSerializer,
    VerifyStudentOTPSerializer,
)
from students.models import Student

logger = logging.getLogger(__name__)


class StudentRegistrationEmailError(Exception):
    pass


class LoginAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = LoginSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_401_UNAUTHORIZED,
            )

        user = serializer.validated_data["user"]
        profile = serializer.validated_data["profile"]

        refresh = RefreshToken.for_user(user)
        user_data = {
            "id": user.id,
            "username": user.username,
            "first_name": user.first_name,
            "last_name": user.last_name,
            "email": user.email,
            "role": profile.role,
        }
        if profile.role == UserProfile.Role.STUDENT:
            enrollment_number = (
                StudentRegistrationOTP.objects
                .filter(username__iexact=user.username, is_verified=True)
                .order_by("-created_at")
                .values_list("enrollment_number", flat=True)
                .first()
            )
            if enrollment_number:
                user_data["enrollment_number"] = enrollment_number

        return Response(
            {
                "message": "Login successful.",
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": user_data,
            },
            status=status.HTTP_200_OK,
        )


class StudentRegistrationAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = StudentRegistrationSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        data = serializer.validated_data
        student = data["student"]
        enrollment = student.enrollment_number.strip()
        username = data["username"]
        email = data["email"].strip()

        if (
            settings.EMAIL_BACKEND.endswith(".smtp.EmailBackend")
            and not (
                settings.EMAIL_HOST
                and settings.EMAIL_HOST_USER
                and settings.EMAIL_HOST_PASSWORD
                and settings.DEFAULT_FROM_EMAIL
            )
        ):
            return Response(
                {
                    "detail": (
                        "Email delivery is not configured. Set "
                        "EMAIL_HOST_USER and EMAIL_HOST_PASSWORD in the "
                        "backend environment, then restart Django."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        otp_value = f"{secrets.randbelow(900000) + 100000}"
        otp_hash = "sha256$" + hashlib.sha256(
            otp_value.encode()
        ).hexdigest()

        try:
            with transaction.atomic():
                # Replace only inactive student accounts created by an
                # unverified registration for this enrollment.
                previous_registrations = list(
                    StudentRegistrationOTP.objects.filter(
                        enrollment_number=enrollment,
                        is_verified=False,
                    )
                )
                for previous in previous_registrations:
                    previous_username = (
                        previous.username.strip() or enrollment
                    )
                    previous_user = User.objects.filter(
                        username=previous_username,
                        is_active=False,
                        profile__role=UserProfile.Role.STUDENT,
                        profile__is_active=False,
                    ).first()
                    if previous_user:
                        previous_user.delete()

                StudentRegistrationOTP.objects.filter(
                    enrollment_number=enrollment,
                    is_verified=False,
                ).delete()

                user = User.objects.create_user(
                    username=username,
                    password=data["password"],
                    first_name=student.first_name,
                    last_name=student.last_name,
                    email=email,
                    is_active=False,
                )

                UserProfile.objects.create(
                    user=user,
                    role="STUDENT",
                    mobile=data["mobile"],
                    is_active=False,
                )

                StudentRegistrationOTP.objects.create(
                    enrollment_number=enrollment,
                    username=username,
                    mobile=data["mobile"],
                    email=email,
                    otp=otp_hash,
                    expires_at=timezone.now() + timedelta(minutes=10),
                )

                try:
                    sent = send_mail(
                        subject="Smart Exam Management - Student OTP",
                        message=(
                            f"Hello {student.first_name},\n\n"
                            f"Your student registration OTP is: "
                            f"{otp_value}\n\n"
                            "This OTP expires in 10 minutes. "
                            "Do not share it with anyone."
                        ),
                        from_email=getattr(
                            settings,
                            "DEFAULT_FROM_EMAIL",
                            None,
                        ),
                        recipient_list=[email],
                        fail_silently=False,
                    )
                except Exception as exc:
                    raise StudentRegistrationEmailError from exc

                if sent != 1:
                    raise StudentRegistrationEmailError(
                        "Email backend did not accept the message."
                    )

        except StudentRegistrationEmailError:
            logger.exception("Student registration OTP email delivery failed.")
            return Response(
                {
                    "detail": (
                        "Registration could not send the OTP email. "
                        "Check the backend email settings and try again."
                    )
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception:
            logger.exception(
                "Student registration could not create the pending account."
            )
            return Response(
                {
                    "detail": (
                        "Registration could not be saved. Check that the "
                        "latest backend migrations have been applied and "
                        "review the Django terminal for the database error."
                    )
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(
            {
                "message": "OTP sent to your email address.",
                "enrollment_number": enrollment,
                "username": username,
                "email": (
                    f"{email[0]}***@{email.split('@', 1)[1]}"
                    if "@" in email
                    else "***"
                ),
            },
            status=status.HTTP_200_OK,
        )


class VerifyStudentOTPAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        serializer = VerifyStudentOTPSerializer(data=request.data)

        if not serializer.is_valid():
            return Response(
                serializer.errors,
                status=status.HTTP_400_BAD_REQUEST,
            )

        registration = serializer.validated_data["registration"]
        enrollment = registration.enrollment_number.strip()

        with transaction.atomic():
            pending_username = (
                registration.username.strip() or enrollment
            )
            user = User.objects.filter(username=pending_username).first()

            if not user:
                return Response(
                    {
                        "detail": (
                            "Pending student account not found. "
                            "Please register again."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                profile = user.profile
            except UserProfile.DoesNotExist:
                return Response(
                    {"detail": "Student role is not configured."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if profile.role != "STUDENT":
                return Response(
                    {"detail": "This account is not a student account."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            user.is_active = True
            user.save(update_fields=["is_active"])

            profile.is_active = True
            profile.save(update_fields=["is_active", "updated_at"])

            registration.is_verified = True
            registration.save(update_fields=["is_verified"])

        return Response(
            {
                "message": "Registration successful. You can now log in.",
                "username": user.username,
            },
            status=status.HTTP_200_OK,
        )


class LinkStudentAccountAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        try:
            profile = request.user.profile
        except UserProfile.DoesNotExist:
            return Response(
                {"detail": "Student role is not configured."},
                status=status.HTTP_403_FORBIDDEN,
            )

        if (
            profile.role != UserProfile.Role.STUDENT
            or not profile.is_active
            or not request.user.is_active
        ):
            return Response(
                {"detail": "An active student login is required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        enrollment = str(
            request.data.get("enrollment_number", "")
        ).strip()
        email = str(request.data.get("email", "")).strip()
        if not enrollment or not email:
            return Response(
                {"detail": "College enrollment number and email are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not re.fullmatch(r"\d{1,50}", enrollment):
            return Response(
                {"enrollment_number": "Enrollment number must contain digits only."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            validate_email(email)
        except ValidationError:
            return Response(
                {"email": "Enter a valid email address."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        student = Student.objects.filter(
            enrollment_number__iexact=enrollment,
            is_active=True,
        ).first()
        if student is None:
            return Response(
                {
                    "detail": (
                        "No active college student record matches that "
                        "enrollment number."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        if not student.email or email.casefold() != student.email.strip().casefold():
            return Response(
                {
                    "detail": (
                        "Enter the same email address saved in your college "
                        "student record. If it is outdated, ask the Exam "
                        "Coordinator to correct it first."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        verified_for_user = StudentRegistrationOTP.objects.filter(
            username__iexact=request.user.username,
            is_verified=True,
        ).order_by("-created_at")
        existing_enrollment = verified_for_user.values_list(
            "enrollment_number",
            flat=True,
        ).first()
        if existing_enrollment:
            if existing_enrollment.casefold() == student.enrollment_number.casefold():
                return Response(
                    {"detail": "This login is already linked to that student."},
                    status=status.HTTP_409_CONFLICT,
                )
            return Response(
                {
                    "detail": (
                        "This login is already linked to a different "
                        "enrollment number. Contact the Exam Coordinator."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        enrollment_owner = StudentRegistrationOTP.objects.filter(
            enrollment_number__iexact=student.enrollment_number,
            is_verified=True,
        ).exclude(
            username__iexact=request.user.username,
        ).exists()
        if enrollment_owner:
            return Response(
                {
                    "detail": (
                        "That enrollment is already linked to another "
                        "student login. Contact the Exam Coordinator."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        pending = StudentRegistrationOTP.objects.filter(
            enrollment_number=student.enrollment_number,
            username__iexact=request.user.username,
            is_verified=False,
        ).order_by("-created_at").first()
        if pending and pending.created_at > timezone.now() - timedelta(seconds=60):
            return Response(
                {
                    "detail": (
                        "An OTP was sent recently. Check the college "
                        "email or wait one minute before requesting another."
                    )
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        otp_value = f"{secrets.randbelow(900000) + 100000}"
        otp_hash = "sha256$" + hashlib.sha256(
            otp_value.encode()
        ).hexdigest()
        registration = StudentRegistrationOTP.objects.create(
            enrollment_number=student.enrollment_number,
            username=request.user.username,
            mobile=student.mobile,
            email=email,
            otp=otp_hash,
            expires_at=timezone.now() + timedelta(minutes=10),
        )
        try:
            sent = send_mail(
                subject="Smart Exam Management - Account Link OTP",
                message=(
                    f"Hello {student.first_name},\n\n"
                    "Use this OTP to securely link your existing student "
                    f"login: {otp_value}\n\n"
                    "This OTP expires in 10 minutes. Do not share it."
                ),
                from_email=getattr(settings, "DEFAULT_FROM_EMAIL", None),
                recipient_list=[email],
                fail_silently=False,
            )
        except Exception:
            registration.delete()
            logger.exception("Student account-link OTP email delivery failed.")
            return Response(
                {
                    "detail": (
                        "OTP email could not be sent. Check backend email "
                        "configuration and try again."
                    )
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        if sent != 1:
            registration.delete()
            logger.error("Student account-link email backend sent no messages.")
            return Response(
                {"detail": "OTP email could not be sent. Try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        return Response(
            {
                "message": "OTP sent to your entered email address.",
                "email": (
                    f"{email[0]}***@{email.split('@', 1)[1]}"
                    if "@" in email
                    else "***"
                ),
                "enrollment_number": student.enrollment_number,
            },
            status=status.HTTP_200_OK,
        )


class VerifyStudentAccountLinkAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        try:
            profile = request.user.profile
        except UserProfile.DoesNotExist:
            return Response(
                {"detail": "Student role is not configured."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if (
            profile.role != UserProfile.Role.STUDENT
            or not profile.is_active
            or not request.user.is_active
        ):
            return Response(
                {"detail": "An active student login is required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        enrollment = str(
            request.data.get("enrollment_number", "")
        ).strip()
        otp_value = str(request.data.get("otp", "")).strip()
        if (
            not re.fullmatch(r"\d{1,50}", enrollment)
            or not re.fullmatch(r"\d{6}", otp_value)
        ):
            return Response(
                {
                    "detail": (
                        "Enter the college enrollment number and "
                        "6-digit OTP."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        registration = (
            StudentRegistrationOTP.objects.select_for_update()
            .filter(
                enrollment_number__iexact=enrollment,
                username__iexact=request.user.username,
                is_verified=False,
            )
            .order_by("-created_at")
            .first()
        )
        if registration is None:
            return Response(
                {"detail": "No active linking OTP found. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if timezone.now() > registration.expires_at:
            return Response(
                {"detail": "OTP expired. Request a new OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if registration.attempts >= 5:
            return Response(
                {"detail": "Too many incorrect attempts. Request a new OTP."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        expected_hash = "sha256$" + hashlib.sha256(
            otp_value.encode()
        ).hexdigest()
        if not hmac.compare_digest(registration.otp, expected_hash):
            registration.attempts += 1
            registration.save(update_fields=["attempts", "updated_at"])
            return Response(
                {"detail": "Invalid OTP."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        student = Student.objects.select_for_update().filter(
            enrollment_number__iexact=registration.enrollment_number,
            is_active=True,
        ).first()
        if student is None:
            return Response(
                {
                    "detail": (
                        "The college student record is no longer active. "
                        "Contact the Exam Coordinator."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        if student.email.strip().casefold() != registration.email.strip().casefold():
            return Response(
                {
                    "detail": (
                        "The college email changed after the OTP was sent. "
                        "Request a new OTP using the current record."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        linked_to_another_user = StudentRegistrationOTP.objects.filter(
            enrollment_number__iexact=student.enrollment_number,
            is_verified=True,
        ).exclude(
            username__iexact=request.user.username,
        ).exists()
        linked_user_to_another_enrollment = StudentRegistrationOTP.objects.filter(
            username__iexact=request.user.username,
            is_verified=True,
        ).exclude(
            enrollment_number__iexact=student.enrollment_number,
        ).exists()
        if linked_to_another_user or linked_user_to_another_enrollment:
            return Response(
                {
                    "detail": (
                        "This student or login is already linked. Contact "
                        "the Exam Coordinator if the link is incorrect."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )

        registration.is_verified = True
        registration.save(update_fields=["is_verified", "updated_at"])
        return Response(
            {
                "message": "Student login linked successfully.",
                "enrollment_number": student.enrollment_number,
            },
            status=status.HTTP_200_OK,
        )
