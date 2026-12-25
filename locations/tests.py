from io import BytesIO

from django.contrib.auth import get_user_model
from django.urls import reverse

from openpyxl import Workbook, load_workbook
from rest_framework.test import APITestCase

from .models import Block, Campus, Floor, Room


class LocationExcelTests(APITestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser(
            username="location-admin",
            email="location-admin@example.test",
            password="test-password",
        )
        self.client.force_authenticate(user=user)
        self.url = reverse("location-excel")

    @staticmethod
    def make_workbook(capacity=20):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus Name",
            "Campus Address",
            "Block Name",
            "Block Code",
            "Floor Number",
            "Floor Name",
            "Room Number",
            "Room Name",
            "Location Code",
            "Location Type",
            "Exam Mode",
            "Capacity",
            "Computer Count",
            "Network Available",
            "Power Backup Available",
            "Is Exam Room",
            "Is Active",
        ])
        worksheet.append([
            "Main Campus",
            "Test address",
            "Engineering Block",
            "ENG",
            1,
            "First Floor",
            "Lab 101",
            "Computer Lab 101",
            "ENG-1-101",
            "LAB",
            "ONLINE",
            capacity,
            20,
            "Yes",
            "Yes",
            "Yes",
            "Yes",
        ])
        output = BytesIO()
        workbook.save(output)
        return output.getvalue()

    def upload_workbook(self, capacity=20):
        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            "locations.xlsx",
            self.make_workbook(capacity),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        return self.client.post(self.url, {"file": upload}, format="multipart")

    def test_downloads_five_column_classroom_template(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Disposition"],
            'attachment; filename="location_template.xlsx"',
        )
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.assertEqual(workbook.sheetnames, ["Location Data", "Instructions"])
        headers = next(workbook["Location Data"].iter_rows(values_only=True))
        self.assertEqual(
            headers,
            (
                "Campus Name",
                "Block Name",
                "Floor Number",
                "Classroom Name",
                "Max Limit",
            ),
        )
        instructions = " ".join(
            str(row[0])
            for row in workbook["Instructions"].iter_rows(values_only=True)
            if row[0]
        )
        self.assertIn("one classroom per row", instructions)
        self.assertIn("Classroom Name", instructions)
        self.assertIn("Max Limit", instructions)
        self.assertIn("Room Number is generated automatically", instructions)

    def test_upload_creates_and_updates_location_hierarchy(self):
        first_response = self.upload_workbook()

        self.assertEqual(first_response.status_code, 200, first_response.data)
        self.assertEqual(first_response.data["rooms_created"], 1)
        self.assertEqual(first_response.data["rooms_updated"], 0)
        self.assertEqual(Campus.objects.count(), 1)
        self.assertEqual(Block.objects.count(), 1)
        self.assertEqual(Floor.objects.count(), 1)
        self.assertEqual(Room.objects.count(), 1)
        room = Room.objects.get()
        self.assertTrue(room.internet_available)
        self.assertTrue(room.power_backup_available)

        second_response = self.upload_workbook(capacity=24)

        self.assertEqual(second_response.status_code, 200, second_response.data)
        self.assertEqual(second_response.data["rooms_created"], 0)
        self.assertEqual(second_response.data["rooms_updated"], 1)
        self.assertEqual(Room.objects.count(), 1)
        self.assertEqual(Room.objects.get().capacity, 24)

    def test_upload_accepts_internet_available_column_alias(self):
        workbook = load_workbook(BytesIO(self.make_workbook()))
        workbook.active["N1"] = "Internet Available"
        output = BytesIO()
        workbook.save(output)

        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            "locations.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response = self.client.post(self.url, {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(Room.objects.get().internet_available)

    def test_upload_accepts_compact_classroom_columns_and_room_limit(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus",
            "Block",
            "Floor",
            "Classroom Name",
            "Limit",
        ])
        worksheet.append(["Main Campus", "Science", 1, "C-101", 40])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        room = Room.objects.get()
        self.assertTrue(room.room_number.startswith("AUTO-"))
        self.assertEqual(room.room_name, "C-101")
        self.assertEqual(room.capacity, 40)
        self.assertEqual(room.location_type, "CLASSROOM")
        self.assertEqual(room.exam_mode, "WRITTEN")

    def test_upload_generates_room_number_and_updates_by_room_name(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Room Name",
            "Capacity",
        ])
        worksheet.append(["Main Campus", "Science", 1, "C-102", 40])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        room = Room.objects.get()
        generated_number = room.room_number
        self.assertEqual(generated_number, "AUTO-001")
        self.assertEqual(room.room_name, "C-102")

        workbook.active["E2"] = 44
        output = BytesIO()
        workbook.save(output)
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        update_response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(update_response.status_code, 200, update_response.data)
        self.assertEqual(Room.objects.count(), 1)
        room.refresh_from_db()
        self.assertEqual(room.room_number, generated_number)
        self.assertEqual(room.capacity, 44)

    def test_upload_generates_room_numbers_for_named_classrooms(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Classroom Name",
            "Capacity",
        ])
        worksheet.append(["Main Campus", "Science", 1, "C-104", 40])
        worksheet.append(["Main Campus", "Science", 1, "C-105", 35])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            set(Room.objects.values_list("room_number", flat=True)),
            {"AUTO-001", "AUTO-002"},
        )
        repeated_response = self.client.post(
            self.url,
            {
                "file": SimpleUploadedFile(
                    "classrooms.xlsx",
                    output.getvalue(),
                    content_type=(
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                )
            },
            format="multipart",
        )
        self.assertEqual(
            repeated_response.status_code,
            200,
            repeated_response.data,
        )
        self.assertEqual(Room.objects.count(), 2)
        self.assertEqual(repeated_response.data["rooms_updated"], 2)

    def test_upload_rejects_missing_classroom_name(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Classroom Name",
            "Max Limit",
        ])
        worksheet.append(["Main Campus", "Science", 1, "", 40])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("Classroom Name is required", response.data["detail"])

    def test_upload_finds_location_rows_on_nonfirst_sheet(self):
        workbook = Workbook()
        workbook.active.title = "Instructions"
        data_sheet = workbook.create_sheet("My Locations")
        data_sheet.append([
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Room Name",
            "Capacity",
        ])
        data_sheet.append(["Main Campus", "Science", 1, "C-103", 40])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "classrooms.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Room.objects.get().room_name, "C-103")

    def test_empty_location_template_explains_where_to_add_rows(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Room Number",
            "Capacity",
        ])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "empty_locations.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("template", response.data["detail"])
        self.assertIn("Max Limit", response.data["detail"])
        self.assertIn(
            "Room Number is generated automatically",
            response.data["detail"],
        )

    def test_upload_imports_online_lab_from_lab_specific_columns(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.append([
            "Campus",
            "Campus Address",
            "Block",
            "Floor",
            "Lab Name",
            "Maximum Students",
            "Computers",
        ])
        worksheet.append([
            "Main Campus",
            "Test address",
            "Engineering",
            2,
            "Computer Lab 201",
            28,
            24,
        ])
        output = BytesIO()
        workbook.save(output)
        from django.core.files.uploadedfile import SimpleUploadedFile
        upload = SimpleUploadedFile(
            "online_labs.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )

        response = self.client.post(
            self.url,
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 200, response.data)
        room = Room.objects.get()
        self.assertEqual(room.room_number, "AUTO-001")
        self.assertEqual(room.room_name, "Computer Lab 201")
        self.assertEqual(room.location_type, "LAB")
        self.assertEqual(room.exam_mode, "ONLINE")
        self.assertEqual(room.capacity, 28)
        self.assertEqual(room.computer_count, 24)
        self.assertTrue(room.internet_available)
        self.assertFalse(room.power_backup_available)

    def test_upload_rejects_invalid_lab_network_data(self):
        data = self.make_workbook()
        workbook = load_workbook(BytesIO(data))
        workbook.active["N2"] = "No"
        output = BytesIO()
        workbook.save(output)

        from django.core.files.uploadedfile import SimpleUploadedFile

        upload = SimpleUploadedFile(
            "locations.xlsx",
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response = self.client.post(self.url, {"file": upload}, format="multipart")

        self.assertEqual(response.status_code, 400)
        self.assertIn("Network Available", response.data["detail"])
        self.assertEqual(Campus.objects.count(), 0)
