
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from io import BytesIO
from openpyxl import load_workbook

from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import UserProfile
from faculty.models import Faculty
from students.models import Department


User = get_user_model()


class FacultyBackendTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user(
            username="faculty_test_admin",
            password="AdminPassword@123",
            is_staff=True,
        )

        cls.faculty_user = User.objects.create_user(
            username="faculty_test_login",
            password="OriginalPassword@123",
        )

        cls.inactive_user = User.objects.create_user(
            username="faculty_test_inactive",
            password="InactivePassword@123",
            is_active=False,
        )

        UserProfile.objects.create(
            user=cls.faculty_user,
            role=UserProfile.Role.FACULTY,
            is_active=True,
        )

        UserProfile.objects.create(
            user=cls.inactive_user,
            role=UserProfile.Role.FACULTY,
            is_active=True,
        )

        cls.department = Department.objects.create(
            department_code="FTEST",
            department_name="Faculty Test Department",
        )

        cls.faculty = cls.make_faculty("FTEST-001")
        cls.second_faculty = cls.make_faculty("FTEST-002")

    @classmethod
    def make_faculty(cls, employee_id):
        return Faculty.objects.create(
            employee_id=employee_id,
            first_name="Test",
            last_name="Faculty",
            department=cls.department,
            email=f"{employee_id.lower()}@example.com",
            mobile="9876543210",
            designation="Lecturer",
            is_active=True,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.admin)

    def detail_url(self, faculty=None):
        faculty = faculty or self.faculty
        return reverse(
            "faculty-detail",
            kwargs={"pk": faculty.pk},
        )

    def link_url(self, faculty=None):
        faculty = faculty or self.faculty
        return reverse(
            "faculty-link-existing-login",
            kwargs={"pk": faculty.pk},
        )

    def test_faculty_list_requires_authentication(self):
        self.client.force_authenticate(user=None)

        response = self.client.get(reverse("faculty-list"))

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_admin_can_list_faculty(self):
        response = self.client.get(reverse("faculty-list"))

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_search_by_employee_id(self):
        response = self.client.get(
            reverse("faculty-list"),
            {"search": "FTEST-001"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        results = response.data
        self.assertTrue(
            any(item["employee_id"] == "FTEST-001" for item in results)
        )

    def test_filter_by_department_id(self):
        response = self.client.get(
            reverse("faculty-list"),
            {"department": str(self.department.pk)},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        for item in response.data:
            self.assertEqual(item["department"], self.department.pk)

    def test_faculty_excel_import_generates_employee_id_when_omitted(self):
        upload = SimpleUploadedFile(
            "faculty.csv",
            (
                "Name,Dept,Email,Mobile\n"
                "Import Faculty,FTEST,import-faculty@example.test,9876543212\n"
            ).encode(),
            content_type="text/csv",
        )

        response = self.client.post(
            reverse("faculty-import-excel"),
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["added"], 1)
        faculty = Faculty.objects.get(email="import-faculty@example.test")
        self.assertTrue(faculty.employee_id.startswith("AUTO-"))
        self.assertEqual(faculty.department, self.department)

    def test_empty_faculty_import_explains_required_data_rows_in_english(self):
        upload = SimpleUploadedFile(
            "faculty.csv",
            b"Name,Dept,Email\n",
            content_type="text/csv",
        )

        response = self.client.post(
            reverse("faculty-import-excel"),
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("No faculty data rows were found", response.data["detail"])
        self.assertIn("Name and Dept are required", response.data["detail"])
        self.assertFalse(
            any("\u0900" <= char <= "\u097f" for char in response.data["detail"])
        )

    def test_faculty_excel_import_creates_active_login_from_username_password(self):
        upload = SimpleUploadedFile(
            "faculty.csv",
            (
                "Name,Dept,Username,Password,Email\n"
                "Import Faculty,FTEST,faculty.imported,TempPass123!,"
                "imported.faculty@example.test\n"
            ).encode(),
            content_type="text/csv",
        )

        response = self.client.post(
            reverse("faculty-import-excel"),
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["added"], 1)
        self.assertEqual(response.data["logins_created"], 1)
        self.assertEqual(response.data["active_without_login"], 0)
        faculty = Faculty.objects.get(user__username="faculty.imported")
        self.assertTrue(faculty.is_active)
        self.assertTrue(faculty.user.is_active)
        self.assertTrue(faculty.user.check_password("TempPass123!"))
        self.assertEqual(
            faculty.user.profile.role,
            UserProfile.Role.FACULTY,
        )
        self.assertNotIn("TempPass123!", str(response.data))

    def test_faculty_excel_import_links_existing_login_without_changing_password(self):
        self.faculty_user.set_password("ExistingPass123!")
        self.faculty_user.save(update_fields=["password"])
        upload = SimpleUploadedFile(
            "faculty.csv",
            (
                "Name,Dept,Employee ID,Username,Password\n"
                f"Test Faculty,FTEST,{self.faculty.employee_id},"
                "faculty_test_login,IgnoredPass123!\n"
            ).encode(),
            content_type="text/csv",
        )

        response = self.client.post(
            reverse("faculty-import-excel"),
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["logins_linked"], 1)
        self.assertEqual(response.data["logins_created"], 0)
        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.user, self.faculty_user)
        self.assertTrue(self.faculty_user.check_password("ExistingPass123!"))

    def test_downloads_faculty_template_without_required_employee_id(self):
        response = self.client.get(reverse("faculty-import-excel"))

        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        headers = next(workbook["Faculty"].iter_rows(values_only=True))
        self.assertEqual(headers[:2], ("Name", "Dept"))
        self.assertIn("Username", headers)
        self.assertIn("Password", headers)
        self.assertIn("Employee ID", headers)

    def test_create_faculty_creates_linked_login(self):
        response = self.client.post(
            reverse("faculty-list"),
            {
                "employee_id": "FTEST-003",
                "first_name": "New",
                "last_name": "Faculty",
                "department": self.department.pk,
                "email": "new.faculty@example.com",
                "mobile": "9876543211",
                "designation": "Lecturer",
                "is_active": True,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        faculty = Faculty.objects.get(employee_id="FTEST-003")
        faculty.refresh_from_db()

        self.assertIsNotNone(faculty.user_id)

        user = faculty.user
        self.assertTrue(user.is_active)

        profile = UserProfile.objects.get(user=user)
        self.assertEqual(profile.role, UserProfile.Role.FACULTY)

        credentials = response.data["generated_credentials"]
        self.assertEqual(credentials["username"], user.username)
        self.assertTrue(
            user.check_password(credentials["temporary_password"])
        )

    def test_existing_login_links_without_password_change(self):
        response = self.client.post(
            self.link_url(),
            {
                "username": self.faculty_user.username,
                "employee_id": self.faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.user_id, self.faculty_user.pk)

        self.faculty_user.refresh_from_db()
        self.assertTrue(
            self.faculty_user.check_password("OriginalPassword@123")
        )

    def test_unknown_username_is_rejected(self):
        response = self.client.post(
            self.link_url(),
            {
                "username": "unknown_faculty_login",
                "employee_id": self.faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

        self.faculty.refresh_from_db()
        self.assertIsNone(self.faculty.user_id)

    def test_inactive_login_is_rejected(self):
        response = self.client.post(
            self.link_url(),
            {
                "username": self.inactive_user.username,
                "employee_id": self.faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.faculty.refresh_from_db()
        self.assertIsNone(self.faculty.user_id)

    def test_employee_id_mismatch_is_rejected(self):
        response = self.client.post(
            self.link_url(),
            {
                "username": self.faculty_user.username,
                "employee_id": "WRONG-EMPLOYEE-ID",
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_linked_login_cannot_be_linked_to_second_faculty(self):
        first_response = self.client.post(
            self.link_url(self.faculty),
            {
                "username": self.faculty_user.username,
                "employee_id": self.faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(first_response.status_code, status.HTTP_200_OK)

        second_response = self.client.post(
            self.link_url(self.second_faculty),
            {
                "username": self.faculty_user.username,
                "employee_id": self.second_faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.second_faculty.refresh_from_db()
        self.assertIsNone(self.second_faculty.user_id)

    def test_already_linked_faculty_cannot_be_relinked(self):
        self.faculty.user = self.faculty_user
        self.faculty.save(update_fields=["user"])

        another_user = User.objects.create_user(
            username="another_faculty_login",
            password="AnotherPassword@123",
        )

        UserProfile.objects.create(
            user=another_user,
            role=UserProfile.Role.FACULTY,
            is_active=True,
        )

        response = self.client.post(
            self.link_url(),
            {
                "username": another_user.username,
                "employee_id": self.faculty.employee_id,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.user_id, self.faculty_user.pk)

    def test_missing_username_is_rejected(self):
        response = self.client.post(
            self.link_url(),
            {"employee_id": self.faculty.employee_id},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_non_manager_cannot_create_faculty(self):
        regular_user = User.objects.create_user(
            username="faculty_regular_user",
            password="RegularPassword@123",
        )

        UserProfile.objects.create(
            user=regular_user,
            role=UserProfile.Role.FACULTY,
            is_active=True,
        )

        self.client.force_authenticate(user=regular_user)

        response = self.client.post(
            reverse("faculty-list"),
            {
                "employee_id": "FTEST-DENIED",
                "first_name": "Denied",
                "department": self.department.pk,
                "is_active": True,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.assertFalse(
            Faculty.objects.filter(employee_id="FTEST-DENIED").exists()
        )

    def test_non_manager_cannot_update_faculty(self):
        regular_user = User.objects.create_user(
            username="faculty_regular_editor",
            password="RegularPassword@123",
        )

        UserProfile.objects.create(
            user=regular_user,
            role=UserProfile.Role.FACULTY,
            is_active=True,
        )

        self.client.force_authenticate(user=regular_user)

        response = self.client.patch(
            self.detail_url(),
            {"first_name": "Changed"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.first_name, "Test")

    def test_manager_can_update_faculty(self):
        response = self.client.patch(
            self.detail_url(),
            {"first_name": "Updated"},
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.faculty.refresh_from_db()
        self.assertEqual(self.faculty.first_name, "Updated")

    def test_delete_deactivates_instead_of_removing_faculty(self):
        self.faculty.user = self.faculty_user
        self.faculty.save(update_fields=["user"])

        response = self.client.delete(self.detail_url())

        self.assertEqual(
            response.status_code,
            status.HTTP_204_NO_CONTENT,
        )

        self.faculty.refresh_from_db()
        self.faculty_user.refresh_from_db()

        self.assertFalse(self.faculty.is_active)
        self.assertEqual(self.faculty.user_id, self.faculty_user.pk)
        self.assertFalse(self.faculty_user.is_active)

        self.assertTrue(
            Faculty.objects.filter(pk=self.faculty.pk).exists()
        )
