import hashlib
import re
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.management.commands.create_exam_coordinator import Command
from accounts.coordinator_views import (
    DirectorCoordinatorAssignmentAPIView,
    DirectorManagedAccountAPIView,
)
from accounts.models import StudentRegistrationOTP, UserProfile
from accounts.views import (
    LoginAPIView,
    LinkStudentAccountAPIView,
    StudentRegistrationAPIView,
    VerifyStudentAccountLinkAPIView,
    VerifyStudentOTPAPIView,
)
from students.models import Department, Semester, Student


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class StudentAccountFlowTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="ME",
            department_name="Mechanical",
        )
        self.semester = Semester.objects.create(
            semester_number=4,
            academic_year="2026-27",
        )
        self.student = Student.objects.create(
            enrollment_number="20260001",
            first_name="Test",
            last_name="Student",
            division="A",
            department=self.department,
            semester=self.semester,
            email="student@example.test",
            mobile="9876543210",
        )
        self.factory = APIRequestFactory()

    def create_pending_registration(self, *, otp="123456", expires_at=None):
        user = get_user_model().objects.create_user(
            username="pending-otp-student",
            password="Ab@123",
            is_active=False,
        )
        UserProfile.objects.create(
            user=user,
            role=UserProfile.Role.STUDENT,
            is_active=False,
        )
        registration = StudentRegistrationOTP.objects.create(
            enrollment_number=self.student.enrollment_number,
            username=user.username,
            email="student@example.test",
            otp="sha256$" + hashlib.sha256(otp.encode()).hexdigest(),
            expires_at=expires_at or timezone.now() + timedelta(minutes=10),
        )
        return user, registration

    def verify_registration_otp(self, otp):
        request = self.factory.post(
            "/api/auth/student/verify-otp/",
            {
                "enrollment_number": self.student.enrollment_number,
                "otp": otp,
            },
            format="json",
        )
        return VerifyStudentOTPAPIView.as_view()(request)

    def test_registration_rejects_non_numeric_enrollment_number(self):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": "ENR-2026-01",
                "username": "numeric-check",
                "email": "student@example.test",
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )

        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("digits only", str(response.data["enrollment_number"]))

    def test_registration_uses_email_otp_without_registered_mobile(self):
        self.student.mobile = ""
        self.student.save(update_fields=["mobile"])
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "username": "email-only-student",
                "email": "student.personal@example.test",
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )

        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["email"], "s***@example.test")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["student.personal@example.test"])
        profile = UserProfile.objects.get(user__username="email-only-student")
        self.assertEqual(profile.mobile, "")
        registration = StudentRegistrationOTP.objects.get(
            username="email-only-student"
        )
        self.assertEqual(registration.mobile, "")
        self.assertEqual(registration.email, "student.personal@example.test")
        self.assertEqual(
            registration.email,
            mail.outbox[0].to[0],
        )

    def test_student_chooses_username_password_and_logs_in_after_otp(self):
        password = "Ab@123"
        username = "my-student-login"
        registration_request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "username": username,
                "mobile": self.student.mobile,
                "email": "student.personal@example.test",
                "password": password,
                "confirm_password": password,
            },
            format="json",
        )
        registration_response = StudentRegistrationAPIView.as_view()(
            registration_request
        )

        self.assertEqual(registration_response.status_code, 200)
        self.assertEqual(
            registration_response.data["enrollment_number"],
            self.student.enrollment_number,
        )
        self.assertEqual(registration_response.data["username"], username)
        registration = StudentRegistrationOTP.objects.get(
            enrollment_number=self.student.enrollment_number,
            username=username,
        )
        self.assertEqual(registration.email, "student.personal@example.test")
        user = UserProfile.objects.get(user__username=username).user
        self.assertTrue(user.check_password(password))
        self.assertFalse(user.is_active)
        self.assertEqual(len(mail.outbox), 1)

        otp_match = re.search(r"OTP is: (\d{6})", mail.outbox[0].body)
        self.assertIsNotNone(otp_match)
        verify_request = self.factory.post(
            "/api/auth/student/verify-otp/",
            {
                "enrollment_number": self.student.enrollment_number,
                "otp": otp_match.group(1),
            },
            format="json",
        )
        verify_response = VerifyStudentOTPAPIView.as_view()(verify_request)

        self.assertEqual(verify_response.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)

        login_request = self.factory.post(
            "/api/auth/login/",
            {
                "username": username,
                "password": password,
            },
            format="json",
        )
        login_response = LoginAPIView.as_view()(login_request)

        self.assertEqual(login_response.status_code, 200)
        self.assertEqual(
            login_response.data["user"]["username"],
            username,
        )
        self.assertEqual(login_response.data["user"]["role"], "STUDENT")
        self.assertEqual(
            login_response.data["user"]["enrollment_number"],
            self.student.enrollment_number,
        )

    def test_invalid_registration_otp_increments_attempt_count(self):
        user, registration = self.create_pending_registration()

        response = self.verify_registration_otp("000000")

        self.assertEqual(response.status_code, 400)
        self.assertIn("Invalid OTP", str(response.data))
        registration.refresh_from_db()
        user.refresh_from_db()
        self.assertEqual(registration.attempts, 1)
        self.assertFalse(user.is_active)

    def test_expired_registration_otp_cannot_activate_account(self):
        user, registration = self.create_pending_registration(
            expires_at=timezone.now() - timedelta(seconds=1),
        )

        response = self.verify_registration_otp("123456")

        self.assertEqual(response.status_code, 400)
        self.assertIn("OTP has expired", str(response.data))
        registration.refresh_from_db()
        user.refresh_from_db()
        self.assertEqual(registration.attempts, 0)
        self.assertFalse(user.is_active)

    def test_registration_otp_is_blocked_after_five_incorrect_attempts(self):
        user, registration = self.create_pending_registration()

        for _attempt in range(5):
            response = self.verify_registration_otp("000000")
            self.assertEqual(response.status_code, 400)

        response = self.verify_registration_otp("123456")

        self.assertEqual(response.status_code, 400)
        self.assertIn("Too many incorrect attempts", str(response.data))
        registration.refresh_from_db()
        user.refresh_from_db()
        self.assertEqual(registration.attempts, 5)
        self.assertFalse(user.is_active)

    def test_registration_uses_enrollment_and_college_mobile_by_default(self):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": self.student.email,
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )
        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["username"],
            self.student.enrollment_number,
        )
        profile = UserProfile.objects.get(
            user__username=self.student.enrollment_number
        )
        self.assertEqual(profile.mobile, self.student.mobile)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.student.email])

    def test_registration_accepts_email_different_from_college_record(self):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": "other@example.test",
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )
        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        registration = StudentRegistrationOTP.objects.get(
            enrollment_number=self.student.enrollment_number,
        )
        self.assertEqual(registration.email, "other@example.test")
        self.assertEqual(mail.outbox[0].to, ["other@example.test"])

    def test_registration_rejects_password_without_required_characters(self):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": self.student.email,
                "password": "abc123",
                "confirm_password": "abc123",
            },
            format="json",
        )
        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.data)
        self.assertEqual(len(mail.outbox), 0)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="smtp.gmail.com",
        EMAIL_HOST_USER="",
        EMAIL_HOST_PASSWORD="",
        DEFAULT_FROM_EMAIL="",
    )
    def test_registration_requires_smtp_credentials_for_real_email(self):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "username": "missing-email-config",
                "email": self.student.email,
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )

        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 503)
        self.assertIn("EMAIL_HOST_USER", response.data["detail"])
        self.assertFalse(
            UserProfile.objects.filter(
                user__username="missing-email-config"
            ).exists()
        )

    @patch("accounts.views.send_mail", side_effect=OSError("SMTP unavailable"))
    def test_registration_reports_email_delivery_failure(self, _send_mail):
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "username": "email-failure-student",
                "email": self.student.email,
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )

        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 500)
        self.assertIn("email settings", response.data["detail"])
        self.assertFalse(
            UserProfile.objects.filter(
                user__username="email-failure-student"
            ).exists()
        )

    def test_registration_rejects_username_already_in_use(self):
        from django.contrib.auth.models import User

        User.objects.create_user(username="chosen-name", password="pass12345")
        request = self.factory.post(
            "/api/auth/student/register/",
            {
                "enrollment_number": self.student.enrollment_number,
                "username": "chosen-name",
                "mobile": self.student.mobile,
                "email": self.student.email,
                "password": "Ab@123",
                "confirm_password": "Ab@123",
            },
            format="json",
        )
        response = StudentRegistrationAPIView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("username", response.data)

    def test_student_can_retry_pending_registration_with_another_username(self):
        payload = {
            "enrollment_number": self.student.enrollment_number,
            "mobile": self.student.mobile,
            "email": self.student.email,
            "password": "Ab@123",
            "confirm_password": "Ab@123",
        }
        first_request = self.factory.post(
            "/api/auth/student/register/",
            {**payload, "username": "first-choice"},
            format="json",
        )
        first_response = StudentRegistrationAPIView.as_view()(first_request)
        self.assertEqual(first_response.status_code, 200)

        retry_request = self.factory.post(
            "/api/auth/student/register/",
            {**payload, "username": "second-choice"},
            format="json",
        )
        retry_response = StudentRegistrationAPIView.as_view()(retry_request)

        self.assertEqual(retry_response.status_code, 200)
        self.assertFalse(
            UserProfile.objects.filter(user__username="first-choice").exists()
        )
        self.assertTrue(
            UserProfile.objects.filter(user__username="second-choice").exists()
        )

    def test_lookup_returns_full_academic_profile_but_masks_contacts(self):
        from students.views import StudentEnrollmentLookupAPIView

        request = self.factory.get(
            "/api/students/lookup/",
            {"enrollment_number": self.student.enrollment_number},
        )
        response = StudentEnrollmentLookupAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["name"], "Test Student")
        self.assertEqual(response.data["department"]["name"], "Mechanical")
        self.assertEqual(response.data["semester"]["semester_number"], 4)
        self.assertEqual(response.data["semester"]["academic_year"], "2026-27")
        self.assertEqual(response.data["year"], "2nd Year")
        self.assertEqual(response.data["division"], "A")
        self.assertEqual(response.data["academic_year"], "2026-27")
        self.assertEqual(response.data["email"], "s***@example.test")
        self.assertEqual(response.data["mobile"], "******3210")

    def test_student_record_can_be_fetched_before_login(self):
        from students.views import StudentEnrollmentLookupAPIView

        request = self.factory.get(
            "/api/students/lookup/",
            {"enrollment_number": self.student.enrollment_number},
        )
        response = StudentEnrollmentLookupAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["enrollment_number"], "20260001")

    def test_lookup_rejects_non_numeric_enrollment_number(self):
        from students.views import StudentEnrollmentLookupAPIView

        request = self.factory.get(
            "/api/students/lookup/",
            {"enrollment_number": "ENR-2026-01"},
        )

        response = StudentEnrollmentLookupAPIView.as_view()(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("digits only", response.data["detail"])


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ExistingStudentAccountLinkTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="EL",
            department_name="Electrical",
        )
        self.semester = Semester.objects.create(
            semester_number=2,
            academic_year="2026-27",
        )
        self.student = Student.objects.create(
            enrollment_number="20260002",
            first_name="Link",
            last_name="Student",
            division="A",
            department=self.department,
            semester=self.semester,
            email="linkstudent@example.test",
            mobile="9876543210",
        )
        self.user = get_user_model().objects.create_user(
            username="student",
            password="TestPassword123!",
        )
        UserProfile.objects.create(
            user=self.user,
            role=UserProfile.Role.STUDENT,
            mobile="",
        )
        self.factory = APIRequestFactory()

    def post_as_student(self, view, path, payload):
        request = self.factory.post(path, payload, format="json")
        force_authenticate(request, user=self.user)
        return view.as_view()(request)

    def test_existing_login_links_to_student_only_after_email_otp(self):
        response = self.post_as_student(
            LinkStudentAccountAPIView,
            "/api/auth/student/link-account/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": self.student.email,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["email"], "l***@example.test")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.student.email])
        self.assertEqual(
            StudentRegistrationOTP.objects.get(
                username=self.user.username,
                enrollment_number=self.student.enrollment_number,
            ).email,
            self.student.email,
        )

        otp_match = re.search(r"login: (\d{6})", mail.outbox[0].body)
        self.assertIsNotNone(otp_match)
        invalid_response = self.post_as_student(
            VerifyStudentAccountLinkAPIView,
            "/api/auth/student/verify-link-otp/",
            {
                "enrollment_number": self.student.enrollment_number,
                "otp": "000000",
            },
        )
        self.assertEqual(invalid_response.status_code, 400)

        verify_response = self.post_as_student(
            VerifyStudentAccountLinkAPIView,
            "/api/auth/student/verify-link-otp/",
            {
                "enrollment_number": self.student.enrollment_number,
                "otp": otp_match.group(1),
            },
        )
        self.assertEqual(verify_response.status_code, 200)

        from students.views import StudentDashboardAPIView

        dashboard_request = self.factory.get("/api/students/me/")
        force_authenticate(dashboard_request, user=self.user)
        dashboard_response = StudentDashboardAPIView.as_view()(dashboard_request)
        self.assertEqual(dashboard_response.status_code, 200)
        self.assertEqual(
            dashboard_response.data["enrollment_number"],
            self.student.enrollment_number,
        )

    def test_link_rejects_enrollment_owned_by_another_login(self):
        StudentRegistrationOTP.objects.create(
            enrollment_number=self.student.enrollment_number,
            username="another-login",
            mobile=self.student.mobile,
            otp="unused",
            expires_at=timezone.now() + timedelta(minutes=10),
            is_verified=True,
        )

        response = self.post_as_student(
            LinkStudentAccountAPIView,
            "/api/auth/student/link-account/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": self.student.email,
            },
        )

        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(mail.outbox), 0)

    def test_link_rejects_email_not_in_college_record(self):
        response = self.post_as_student(
            LinkStudentAccountAPIView,
            "/api/auth/student/link-account/",
            {
                "enrollment_number": self.student.enrollment_number,
                "email": "someone-else@example.test",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)


class DirectorCoordinatorAssignmentTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User

        self.director = User.objects.create_user(
            username="director",
            password="director-password",
        )
        UserProfile.objects.create(
            user=self.director,
            role=UserProfile.Role.DIRECTOR,
        )
        self.coordinator = User.objects.create_user(
            username="exam-coordinator",
            password="coordinator-password",
            first_name="Exam",
            last_name="Coordinator",
        )
        UserProfile.objects.create(
            user=self.coordinator,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        self.admin = User.objects.create_user(
            username="exam-admin",
            first_name="Exam",
            last_name="Admin",
        )
        UserProfile.objects.create(
            user=self.admin,
            role=UserProfile.Role.ADMIN,
        )
        self.factory = APIRequestFactory()

    def test_director_can_assign_an_active_exam_coordinator(self):
        request = self.factory.put(
            "/api/auth/director/coordinator-assignment/",
            {"coordinator_id": self.coordinator.pk},
            format="json",
        )
        force_authenticate(request, user=self.director)

        response = DirectorCoordinatorAssignmentAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["assigned_coordinator"]["id"],
            self.coordinator.pk,
        )

    def test_non_director_cannot_assign_exam_coordinator(self):
        request = self.factory.put(
            "/api/auth/director/coordinator-assignment/",
            {"coordinator_id": self.coordinator.pk},
            format="json",
        )
        force_authenticate(request, user=self.coordinator)

        response = DirectorCoordinatorAssignmentAPIView.as_view()(request)

        self.assertEqual(response.status_code, 403)

    def test_director_can_assign_an_active_admin(self):
        request = self.factory.put(
            "/api/auth/director/coordinator-assignment/",
            {"coordinator_id": self.admin.pk},
            format="json",
        )
        force_authenticate(request, user=self.director)

        response = DirectorCoordinatorAssignmentAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["assigned_coordinator"]["id"],
            self.admin.pk,
        )
        self.assertEqual(response.data["assigned_coordinator"]["role"], "ADMIN")

    def test_assignment_options_include_admin_and_exam_coordinator(self):
        request = self.factory.get(
            "/api/auth/director/coordinator-assignment/"
        )
        force_authenticate(request, user=self.director)

        response = DirectorCoordinatorAssignmentAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        roles = {
            account["role"]
            for account in response.data["coordinators"]
        }
        self.assertEqual(roles, {"ADMIN", "EXAM_COORDINATOR"})

    def test_director_can_create_admin_account_without_returning_password(self):
        password = "Director-Account-92!"
        request = self.factory.post(
            "/api/auth/director/accounts/",
            {
                "role": UserProfile.Role.ADMIN,
                "username": "new-director-admin",
                "password": password,
                "first_name": "New",
                "last_name": "Admin",
            },
            format="json",
        )
        force_authenticate(request, user=self.director)

        response = DirectorManagedAccountAPIView.as_view()(request)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["role"], UserProfile.Role.ADMIN)
        self.assertNotIn("password", response.data)
        admin = get_user_model().objects.get(username="new-director-admin")
        self.assertTrue(admin.is_active)
        self.assertTrue(admin.check_password(password))
        self.assertEqual(admin.profile.role, UserProfile.Role.ADMIN)

    def test_director_can_create_exam_coordinator_account(self):
        request = self.factory.post(
            "/api/auth/director/accounts/",
            {
                "role": UserProfile.Role.EXAM_COORDINATOR,
                "username": "new-director-coordinator",
                "password": "Blue!River49Moon",
                "first_name": "New",
                "mobile": "9876543210",
            },
            format="json",
        )
        force_authenticate(request, user=self.director)

        response = DirectorManagedAccountAPIView.as_view()(request)

        self.assertEqual(response.status_code, 201, response.data)
        user = get_user_model().objects.get(
            username="new-director-coordinator"
        )
        self.assertEqual(
            user.profile.role,
            UserProfile.Role.EXAM_COORDINATOR,
        )
        self.assertEqual(user.profile.mobile, "9876543210")

    def test_non_director_cannot_create_managed_account(self):
        request = self.factory.post(
            "/api/auth/director/accounts/",
            {
                "role": UserProfile.Role.ADMIN,
                "username": "blocked-admin",
                "password": "Director-Account-92!",
                "first_name": "Blocked",
            },
            format="json",
        )
        force_authenticate(request, user=self.coordinator)

        response = DirectorManagedAccountAPIView.as_view()(request)

        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            get_user_model().objects.filter(username="blocked-admin").exists()
        )


class CreateExamCoordinatorCommandTests(TestCase):
    def test_command_creates_coordinator_without_echoing_password(self):
        password = "Strong-Passphrase-41!"
        output = StringIO()
        with (
            patch("builtins.input", side_effect=[
                "local-coordinator",
                "Local",
                "Coordinator",
                "",
            ]),
            patch(
                "accounts.management.commands.create_exam_coordinator.getpass",
                side_effect=[password, password],
            ),
        ):
            call_command("create_exam_coordinator", stdout=output)

        profile = UserProfile.objects.select_related("user").get(
            user__username="local-coordinator"
        )
        self.assertEqual(profile.role, UserProfile.Role.EXAM_COORDINATOR)
        self.assertTrue(profile.user.check_password(password))
        self.assertNotIn(password, output.getvalue())

    def test_command_rejects_mismatched_passwords(self):
        with (
            patch("builtins.input", side_effect=[
                "local-coordinator",
                "Local",
                "Coordinator",
                "",
            ]),
            patch(
                "accounts.management.commands.create_exam_coordinator.getpass",
                side_effect=["Strong-Passphrase-41!", "Different-Passphrase-52!"],
            ),
            self.assertRaisesMessage(CommandError, "Passwords do not match."),
        ):
            Command().handle()

        self.assertFalse(
            UserProfile.objects.filter(
                user__username="local-coordinator"
            ).exists()
        )


class NormalizeStudentEnrollmentsCommandTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="NUM",
            department_name="Numeric Test",
        )
        self.semester = Semester.objects.create(
            semester_number=1,
            academic_year="2026-27",
        )
        self.student = Student.objects.create(
            enrollment_number="ENR-00123",
            first_name="Numeric",
            last_name="Student",
            department=self.department,
            semester=self.semester,
        )

    def test_defaults_to_preview_without_changing_records(self):
        output = StringIO()

        call_command("normalize_student_enrollments", stdout=output)

        self.student.refresh_from_db()
        self.assertEqual(self.student.enrollment_number, "ENR-00123")
        self.assertIn("ENR-00123 -> 00123", output.getvalue())
        self.assertIn("Preview only", output.getvalue())

    def test_apply_updates_student_and_registration_enrollment(self):
        user = get_user_model().objects.create_user(
            username=self.student.enrollment_number,
            password="Strong-passphrase-3!",
        )
        registration = StudentRegistrationOTP.objects.create(
            enrollment_number=self.student.enrollment_number,
            username=user.username,
            mobile="",
            otp="unused",
            expires_at=timezone.now() + timedelta(minutes=10),
        )

        call_command("normalize_student_enrollments", apply=True, stdout=StringIO())

        self.student.refresh_from_db()
        user.refresh_from_db()
        registration.refresh_from_db()
        self.assertEqual(self.student.enrollment_number, "00123")
        self.assertEqual(user.username, "00123")
        self.assertEqual(registration.enrollment_number, "00123")

    def test_collision_stops_before_changing_any_record(self):
        Student.objects.create(
            enrollment_number="00123",
            first_name="Existing",
            last_name="Numeric",
            department=self.department,
            semester=self.semester,
        )

        with self.assertRaisesMessage(CommandError, "Resolve the listed"):
            call_command("normalize_student_enrollments", apply=True, stdout=StringIO())

        self.student.refresh_from_db()
        self.assertEqual(self.student.enrollment_number, "ENR-00123")


class SeedDemoDataCommandTests(TestCase):
    def test_command_seeds_synthetic_academic_records_and_staff(self):
        from django.contrib.auth import get_user_model
        from examinations.models import ExamRoomAllocation, ExamTimetableEntry

        password = "Demo-Password-For-Testing-2026!"
        output = StringIO()
        superuser = get_user_model().objects.create_superuser(
            username="site-admin",
            email="site-admin@example.test",
            password=password,
        )
        with patch(
            "accounts.management.commands.seed_demo_data.secrets.token_urlsafe",
            return_value=password,
        ):
            call_command("seed_demo_data", stdout=output)

        self.assertEqual(Student.objects.filter(
            enrollment_number__startswith="DEMO-2026-"
        ).count(), 5)
        self.assertEqual(
            UserProfile.objects.filter(
                role=UserProfile.Role.DIRECTOR
            ).exclude(user=superuser).count(),
            1,
        )
        self.assertEqual(
            UserProfile.objects.filter(
                role=UserProfile.Role.EXAM_COORDINATOR
            ).count(),
            1,
        )
        self.assertEqual(
            UserProfile.objects.filter(role=UserProfile.Role.FACULTY).count(),
            1,
        )
        self.assertEqual(
            UserProfile.objects.get(user=superuser).role,
            UserProfile.Role.ADMIN,
        )
        self.assertEqual(ExamTimetableEntry.objects.count(), 2)
        self.assertEqual(ExamRoomAllocation.objects.count(), 2)
        self.assertEqual(
            UserProfile.objects.filter(
                role=UserProfile.Role.STUDENT,
            ).count(),
            5,
        )
        self.assertEqual(
            StudentRegistrationOTP.objects.filter(
                enrollment_number__startswith="DEMO-2026-",
                is_verified=True,
            ).count(),
            5,
        )
        self.assertIn(password, output.getvalue())
        demo_username = StudentRegistrationOTP.objects.get(
            enrollment_number="DEMO-2026-001",
        ).username
        self.assertTrue(get_user_model().objects.get(
            username=demo_username
        ).check_password(password))

        with patch(
            "accounts.management.commands.seed_demo_data.secrets.token_urlsafe",
            return_value=password,
        ):
            call_command("seed_demo_data", stdout=StringIO())
        self.assertEqual(
            Student.objects.filter(
                enrollment_number__startswith="DEMO-2026-"
            ).count(),
            5,
        )