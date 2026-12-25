from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
import pandas as pd
from openpyxl import load_workbook
from rest_framework.test import APIRequestFactory, APITestCase, force_authenticate

from accounts.models import StudentRegistrationOTP, UserProfile
from faculty.models import Subject
from .models import Department, Semester, Student
from .views import StudentExcelImportAPIView, StudentExcelTemplateAPIView


class StudentDashboardAPIViewTests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="student-login",
            password="test-password",
        )
        self.department = Department.objects.create(
            department_code="TEST",
            department_name="Test Department",
        )
        self.semester = Semester.objects.create(
            semester_number=1,
            academic_year="2026-27",
        )
        self.student = Student.objects.create(
            enrollment_number="100001",
            first_name="Test",
            last_name="Student",
            email="student@example.test",
            mobile="9876543210",
            department=self.department,
            semester=self.semester,
        )
        self.user.email = self.student.email
        self.user.save(update_fields=["email"])
        UserProfile.objects.create(
            user=self.user,
            role=UserProfile.Role.STUDENT,
            mobile=self.student.mobile,
        )
        StudentRegistrationOTP.objects.create(
            enrollment_number=self.student.enrollment_number,
            username=self.user.username,
            mobile="",
            otp="unused",
            expires_at=timezone.now() + timedelta(days=1),
            is_verified=True,
        )
        self.client.force_authenticate(user=self.user)
        self.url = reverse("student-dashboard")

    def test_student_cannot_update_or_delete_student_records(self):
        detail_url = reverse("student-detail", args=[self.student.pk])

        update_response = self.client.put(
            detail_url,
            {
                "enrollment_number": self.student.enrollment_number,
                "course_code": self.student.course_code,
                "seat_number": self.student.seat_number,
                "first_name": "Updated",
                "last_name": self.student.last_name,
                "academic_year": self.student.academic_year,
                "division": self.student.division,
                "department": self.department.pk,
                "semester": self.semester.pk,
                "email": self.student.email,
                "mobile": self.student.mobile,
                "is_active": self.student.is_active,
            },
            format="json",
        )

        self.assertEqual(update_response.status_code, 403)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, "Test")

        delete_response = self.client.delete(detail_url)

        self.assertEqual(delete_response.status_code, 403)
        self.assertTrue(Student.objects.filter(pk=self.student.pk).exists())

    def test_exam_coordinator_can_update_student_record(self):
        coordinator = get_user_model().objects.create_user(
            username="student-record-coordinator",
            password="Safe-Test-Password-37!",
        )
        UserProfile.objects.create(
            user=coordinator,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        self.client.force_authenticate(user=coordinator)
        detail_url = reverse("student-detail", args=[self.student.pk])

        response = self.client.patch(
            detail_url,
            {"first_name": "Updated"},
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.student.refresh_from_db()
        self.assertEqual(self.student.first_name, "Updated")

    def test_returns_only_student_record_linked_to_authenticated_user(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["enrollment_number"],
            self.student.enrollment_number,
        )
        self.assertEqual(
            response.data["department"]["department_name"],
            self.department.department_name,
        )
        self.assertEqual(
            response.data["semester"]["academic_year"],
            self.semester.academic_year,
        )

    def test_dashboard_returns_existing_non_numeric_enrollment_unchanged(self):
        self.student.enrollment_number = "ENR-100001"
        self.student.save(update_fields=["enrollment_number"])
        StudentRegistrationOTP.objects.filter(
            username=self.user.username,
            is_verified=True,
        ).update(enrollment_number=self.student.enrollment_number)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["enrollment_number"],
            "ENR-100001",
        )

    def test_dashboard_includes_backlog_subject_details(self):
        subject = Subject.objects.create(
            subject_code="OLD101",
            subject_name="Backlog Fundamentals",
            department=self.department,
            semester=self.semester,
        )
        self.student.backlog_subjects.add(subject)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["backlog_subjects"][0]["subject_code"],
            "OLD101",
        )

    def test_returns_clear_error_when_student_record_is_missing(self):
        self.student.delete()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)
        self.assertIn("not linked", response.data["detail"])

    def test_matches_legacy_login_using_college_email_and_mobile(self):
        StudentRegistrationOTP.objects.filter(
            enrollment_number=self.student.enrollment_number,
        ).delete()
        self.user.username = "student"
        self.user.save(update_fields=["username"])
        StudentRegistrationOTP.objects.filter(
            enrollment_number=self.student.enrollment_number,
        ).delete()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["enrollment_number"],
            self.student.enrollment_number,
        )

    def test_does_not_guess_when_student_identity_matches_multiple_records(self):
        Student.objects.create(
            enrollment_number="100002",
            first_name="Other",
            email=self.student.email,
            mobile=self.student.mobile,
            department=self.department,
            semester=self.semester,
        )
        StudentRegistrationOTP.objects.filter(
            enrollment_number=self.student.enrollment_number,
        ).delete()
        self.user.username = "student"
        self.user.save(update_fields=["username"])

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 404)

    def test_rejects_authenticated_non_student_user(self):
        UserProfile.objects.filter(user=self.user).update(
            role=UserProfile.Role.ADMIN,
        )

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 403)


class StudentBacklogExcelImportTests(APITestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        user = get_user_model().objects.create_user(
            username="exam-coordinator",
            password="test-password",
        )
        UserProfile.objects.create(
            user=user,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        self.user = user
        self.department = Department.objects.create(
            department_code="BACKLOG",
            department_name="Backlog Department",
        )
        self.semester = Semester.objects.create(
            semester_number=3,
            academic_year="2026-27",
        )
        self.subject = Subject.objects.create(
            subject_code="OLD101",
            subject_name="Backlog Fundamentals",
            department=self.department,
            semester=self.semester,
        )

    def import_frame(self, frame):
        request = self.factory.post(
            reverse("student-import-excel"),
            {
                "file": SimpleUploadedFile(
                    "students.xlsx",
                    b"placeholder",
                    content_type=(
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                )
            },
            format="multipart",
        )
        force_authenticate(request, user=self.user)
        with patch("students.views.read_student_excel", return_value=frame):
            return StudentExcelImportAPIView.as_view()(request)

    def test_imports_backlog_subject_codes_for_each_student(self):
        frame = pd.DataFrame([{
            "EnrollmentNo": "100001",
            "Seat No": "200001",
            "Name": "Backlog Student",
            "Dept": self.department.department_code,
            "Semester": "3",
            "BacklogSubjectCodes": "OLD101",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        student = Student.objects.get(enrollment_number="100001")
        self.assertEqual(
            list(student.backlog_subjects.values_list("subject_code", flat=True)),
            ["OLD101"],
        )

    def test_unknown_backlog_subject_code_is_reported_and_student_is_skipped(self):
        frame = pd.DataFrame([{
            "EnrollmentNo": "100002",
            "Seat No": "200002",
            "Name": "Unknown Subject",
            "Dept": self.department.department_code,
            "Semester": "3",
            "BacklogSubjectCodes": "UNKNOWN99",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["skipped"], 1)
        self.assertIn("UNKNOWN99", response.data["errors"][0]["error"])
        self.assertFalse(
            Student.objects.filter(enrollment_number="100002").exists()
        )

    def test_imports_numeric_ids_course_code_and_academic_year(self):
        frame = pd.DataFrame([{
            "Enrollment No": "001234",
            "Seat No": "00056",
            "Name": "Template Student",
            "Dept": self.department.department_code,
            "Semester": "3",
            "Academic Year": "2026-27",
            "Course Code": "CO",
            "Email": "student@example.test",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        student = Student.objects.get(enrollment_number="001234")
        self.assertEqual(student.seat_number, "00056")
        self.assertEqual(student.academic_year, "2026-27")
        self.assertEqual(student.course_code, "CO")
        self.assertEqual(student.year_of_study, "2")
        self.assertEqual(student.email, "")

    def test_student_import_ignores_email_column_for_existing_records(self):
        Student.objects.create(
            enrollment_number="001236",
            first_name="Existing",
            department=self.department,
            semester=self.semester,
            email="saved@example.test",
        )
        frame = pd.DataFrame([{
            "Enrollment No": "001236",
            "Seat No": "001236",
            "Name": "Existing Student",
            "Dept": self.department.department_code,
            "Semester": "3",
            "Email": "spreadsheet@example.test",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        student = Student.objects.get(enrollment_number="001236")
        self.assertEqual(student.email, "saved@example.test")

    def test_student_import_creates_department_semester_and_appearing_subject(self):
        frame = pd.DataFrame([{
            "Enrollment No": "001235",
            "Seat No": "001235",
            "Name": "New Department Student",
            "Dept": "AI",
            "Semester": "5",
            "Year": "3",
            "Academic Year": "2026-27",
            "Appearing Subject": "AI501, AI502",
            "Email": "ai-student@example.test",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200, response.data)
        student = Student.objects.get(enrollment_number="001235")
        self.assertEqual(student.department.department_code, "AI")
        self.assertEqual(student.semester.semester_number, 5)
        self.assertEqual(student.academic_year, "2026-27")
        self.assertEqual(student.year_of_study, "3")
        self.assertEqual(
            set(student.appearing_subjects.values_list(
                "subject_code",
                flat=True,
            )),
            {"AI501", "AI502"},
        )

    def test_existing_appearing_subject_conflict_imports_students_with_warning(self):
        other_department = Department.objects.create(
                department_code="IT",
                department_name="Information Technology",
        )
        other_semester = Semester.objects.create(
                semester_number=5,
                academic_year="2026-27",
        )
        Subject.objects.create(
                subject_code="IT501",
                subject_name="Software Testing",
                department=other_department,
                semester=other_semester,
        )
        frame = pd.DataFrame([
                {
                    "Enrollment No": f"00123{index}",
                    "Seat No": f"00123{index}",
                    "Name": f"Mismatched Subject {index}",
                    "Dept": self.department.department_code,
                    "Semester": "3",
                    "Appearing Subject": "IT501",
                }
                for index in range(7, 19)
        ])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["added"], 12)
        self.assertEqual(response.data["skipped"], 0)
        self.assertEqual(response.data["errors"], [])
        self.assertEqual(len(response.data["warnings"]), 1)
        self.assertEqual(
                response.data["warnings"][0]["rows"],
                list(range(2, 14)),
        )
        warning = response.data["warnings"][0]
        self.assertIn("IT501", warning["warning"])
        self.assertIn("Information Technology (IT), semester 5", warning["warning"])
        self.assertIn("Backlog Department (BACKLOG), semester 3", warning["warning"])
        self.assertIn("all exams matching their department and semester", warning["allocation_warning"])
        imported_students = Student.objects.filter(
                enrollment_number__in=[f"00123{index}" for index in range(7, 19)]
        )
        self.assertEqual(imported_students.count(), 12)
        self.assertTrue(all(
                student.appearing_subjects.count() == 0
                for student in imported_students
        ))

    def test_rejects_non_numeric_enrollment_or_seat_number(self):
        frame = pd.DataFrame([{
            "Enrollment No": "STU-123",
            "Seat No": "A12",
            "Name": "Invalid IDs",
            "Dept": self.department.department_code,
            "Semester": "3",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["skipped"], 1)
        self.assertEqual(len(response.data["errors"]), 2)
        self.assertFalse(Student.objects.exists())

    def test_seat_number_is_required_for_each_student_row(self):
        frame = pd.DataFrame([{
            "Enrollment No": "001237",
            "Seat No": "",
            "Name": "Missing Seat",
            "Dept": self.department.department_code,
            "Semester": "3",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["skipped"], 1)
        self.assertIn("Seat No is required", response.data["errors"][0]["error"])
        self.assertFalse(Student.objects.exists())

    def test_seat_number_column_is_required(self):
        frame = pd.DataFrame([{
            "Enrollment No": "001238",
            "Name": "Missing Seat Column",
            "Dept": self.department.department_code,
            "Semester": "3",
        }])

        response = self.import_frame(frame)

        self.assertEqual(response.status_code, 400)
        self.assertIn("Seat No", response.data["required_columns"])

    def test_student_template_has_registration_fields_and_text_id_columns(self):
        request = self.factory.get(reverse("student-import-excel-template"))
        force_authenticate(request, user=self.user)

        response = StudentExcelTemplateAPIView.as_view()(request)
        workbook = load_workbook(BytesIO(response.content))
        worksheet = workbook["Students"]

        self.assertEqual(worksheet["A1"].value, "Enrollment No")
        self.assertEqual(worksheet["B1"].value, "Seat No")
        self.assertIn("Academic Year", [
            cell.value for cell in worksheet[1]
        ])
        self.assertIn("Course Code", [
            cell.value for cell in worksheet[1]
        ])
        self.assertNotIn("Email", [
            cell.value for cell in worksheet[1]
        ])
        self.assertTrue(any(
            "Seat No" in row[0].value and "Required" in row[0].value
            for row in workbook["Instructions"].iter_rows(min_row=2)
        ))
        self.assertEqual(worksheet["A2"].number_format, "@")
        self.assertEqual(worksheet["B2"].number_format, "@")
        self.assertEqual(
            worksheet.data_validations.dataValidation[0].sqref,
            "B2:B501",
        )
