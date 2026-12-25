from datetime import datetime, time, timedelta
from io import BytesIO

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIRequestFactory, force_authenticate

from allocation.models import AllocationRun, StudentSeatAllocation
from allocation.serializers import (
    AllocationRunSerializer,
    StudentSeatAllocationSerializer,
)
from accounts.models import UserProfile
from examinations.import_views import TimetableExcelImportAPIView
from examinations.models import (
    ExamRoomAllocation,
    ExamSession,
    ExamTimetableEntry,
)
from examinations.views import (
    ExamRoomAllocationViewSet,
    ExamTimetableEntryViewSet,
)
from examinations.serializers import (
    ExamRoomAllocationSerializer,
    ExamTimetableEntrySerializer,
)
from faculty.models import Subject
from locations.models import Block, Campus, Floor, Room
from students.models import Department, Semester, Student


class TimetableExcelImportTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="ME",
            department_name="Mechanical",
        )
        self.semester = Semester.objects.create(
            semester_number=4,
            academic_year="2026-27",
        )
        self.subject = Subject.objects.create(
            subject_code="ME401",
            subject_name="Applied Mechanics",
            department=self.department,
            semester=self.semester,
        )
        self.session = ExamSession.objects.create(
            session_name="Winter",
            academic_year="2026-27",
            start_date="2026-11-01",
            end_date="2026-11-30",
        )
        self.user = User.objects.create_user(
            username="coordinator",
            password="test-password",
        )
        UserProfile.objects.create(
            user=self.user,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        self.factory = APIRequestFactory()

    def update_timetable_entry(self, entry, exam_date):
        request = self.factory.patch(
            f"/api/examinations/timetable/{entry.pk}/",
            {"exam_date": exam_date},
            format="json",
        )
        force_authenticate(request, user=self.user)
        return ExamTimetableEntryViewSet.as_view(
            {"patch": "partial_update"}
        )(request, pk=entry.pk)

    def create_allocated_exam(self, exam_date):
        other_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Other Paper",
            department=self.department,
            semester=self.semester,
        )
        other_entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=other_subject,
            exam_date=exam_date,
            start_time="14:00",
            end_time="17:00",
            reporting_time="13:30",
        )
        run = AllocationRun.objects.create(
            name="Existing allocated exam",
            timetable_entry=other_entry,
            algorithm="Test",
            status="COMPLETED",
        )
        student = Student.objects.create(
            enrollment_number="123456",
            first_name="Allocated",
            department=self.department,
            semester=self.semester,
        )
        campus = Campus.objects.create(campus_name="Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="A",
            block_code="A",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        room = Room.objects.create(
            floor=floor,
            room_number="101",
            capacity=1,
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=student,
            room=room,
            seat_number="101-1",
        )
        return other_entry

    def test_date_update_is_rejected_when_another_exam_is_allocated_that_day(
        self,
    ):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
        )
        self.create_allocated_exam("2099-11-20")

        response = self.update_timetable_entry(entry, "2099-11-20")

        self.assertEqual(response.status_code, 400)
        self.assertIn("already has seat allocations", str(response.data))
        entry.refresh_from_db()
        self.assertEqual(entry.exam_date.isoformat(), "2026-11-15")

    def test_date_update_allows_date_with_no_other_exam_allocations(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
        )

        response = self.update_timetable_entry(entry, "2099-11-20")

        self.assertEqual(response.status_code, 200, response.data)
        entry.refresh_from_db()
        self.assertEqual(entry.exam_date.isoformat(), "2099-11-20")

    def test_date_update_recalculates_exam_session_date_range(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
        )

        response = self.update_timetable_entry(entry, "2099-12-01")

        self.assertEqual(response.status_code, 200, response.data)
        self.session.refresh_from_db()
        self.assertEqual(self.session.start_date.isoformat(), "2099-12-01")
        self.assertEqual(self.session.end_date.isoformat(), "2099-12-01")

    def test_date_update_rejects_past_date(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
        )
        past_date = timezone.localdate() - timedelta(days=1)

        response = self.update_timetable_entry(entry, past_date.isoformat())

        self.assertEqual(response.status_code, 400)
        self.assertIn("Past dates are not allowed", str(response.data))
        entry.refresh_from_db()
        self.assertEqual(entry.exam_date.isoformat(), "2026-11-15")

    def test_date_update_is_reflected_in_existing_allocations(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
        )
        run = AllocationRun.objects.create(
            name="Existing allocation",
            timetable_entry=entry,
            algorithm="Test",
            status="COMPLETED",
        )
        student = Student.objects.create(
            enrollment_number="123456",
            first_name="Allocated",
            department=self.department,
            semester=self.semester,
        )
        campus = Campus.objects.create(campus_name="Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="A",
            block_code="A",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        room = Room.objects.create(
            floor=floor,
            room_number="101",
            capacity=1,
        )
        seat_allocation = StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=student,
            room=room,
            seat_number="101-1",
        )

        response = self.update_timetable_entry(entry, "2099-11-20")

        self.assertEqual(response.status_code, 200, response.data)
        entry.refresh_from_db()
        run.refresh_from_db()
        seat_allocation.refresh_from_db()
        self.assertEqual(
            AllocationRunSerializer(run).data["exam_date"],
            "2099-11-20",
        )
        self.assertEqual(
            StudentSeatAllocationSerializer(seat_allocation).data["exam_date"],
            "2099-11-20",
        )

    def import_csv(self, content, import_mode=None):
        data = {
            "file": SimpleUploadedFile(
                "timetable.csv",
                content.encode(),
                content_type="text/csv",
            )
        }
        if import_mode:
            data["import_mode"] = import_mode
        request = self.factory.post(
            "/api/examinations/timetable/import-excel/",
            data,
            format="multipart",
        )
        force_authenticate(request, user=self.user)
        return TimetableExcelImportAPIView.as_view()(request)

    def import_xlsx(self, rows):
        workbook = Workbook()
        sheet = workbook.active
        for row in rows:
            sheet.append(row)
        content = BytesIO()
        workbook.save(content)
        request = self.factory.post(
            "/api/examinations/timetable/import-excel/",
            {
                "file": SimpleUploadedFile(
                    "timetable.xlsx",
                    content.getvalue(),
                    content_type=(
                        "application/vnd.openxmlformats-officedocument."
                        "spreadsheetml.sheet"
                    ),
                )
            },
            format="multipart",
        )
        force_authenticate(request, user=self.user)
        return TimetableExcelImportAPIView.as_view()(request)

    def test_import_creates_real_timetable_entry(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Session,Academic Year,"
            "Reporting Time,Faculty Reporting Time\n"
            "ME401,15/11/2026,09:00,12:00,Winter,2026-27,08:30,08:00\n"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["added"], 1)
        entry = ExamTimetableEntry.objects.get()
        self.assertEqual(entry.subject, self.subject)
        self.assertEqual(entry.exam_session, self.session)
        self.assertEqual(str(entry.reporting_time), "08:30:00")
        self.assertEqual(str(entry.faculty_reporting_time), "08:00:00")

    def test_morning_and_afternoon_are_timetable_shifts_not_exam_sessions(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Session,Academic Year\n"
            "ME401,01/12/2026,10:00,13:00,Morning,2026-27\n"
            "ME401,15/01/2027,14:00,17:00,Afternoon,2026-27\n"
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(ExamSession.objects.count(), 1)
        entries = list(
            ExamTimetableEntry.objects.order_by("exam_date")
        )
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].exam_session, self.session)
        self.assertEqual(entries[1].exam_session, self.session)
        self.session.refresh_from_db()
        self.assertEqual(self.session.start_date.isoformat(), "2026-11-01")
        self.assertEqual(self.session.end_date.isoformat(), "2027-01-15")

    def test_online_timetable_import_sets_online_mode(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Session,Academic Year,Reliever Required\n"
            "ME401,15/11/2026,09:00,12:00,Winter,2026-27,No\n",
            import_mode="ONLINE",
        )

        self.assertEqual(response.status_code, 200, response.data)
        entry = ExamTimetableEntry.objects.get()
        self.assertEqual(entry.exam_mode, "ONLINE")
        self.assertFalse(entry.reliever_required)

    def test_online_timetable_import_uses_online_mode_for_every_row(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Exam Mode,Reliever Required\n"
            "ME401,15/11/2026,09:00,12:00,WRITTEN,No\n",
            import_mode="ONLINE",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            ExamTimetableEntry.objects.get().exam_mode,
            "ONLINE",
        )

    def test_regular_timetable_import_uses_written_mode_for_every_row(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Exam Mode\n"
            "ME401,15/11/2026,09:00,12:00,ONLINE\n",
            import_mode="WRITTEN",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            ExamTimetableEntry.objects.get().exam_mode,
            "WRITTEN",
        )

    def test_import_creates_session_from_exam_date_when_missing(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Exam Type\n"
            "ME401,15/01/2027,09:00,12:00,MSBTE\n"
        )

        self.assertEqual(response.status_code, 200, response.data)
        entry = ExamTimetableEntry.objects.get()
        self.assertEqual(entry.exam_session.session_name, "MSBTE")
        self.assertEqual(entry.exam_session.academic_year, "2027-28")
        self.assertEqual(entry.exam_session.start_date.isoformat(), "2027-01-15")
        self.assertEqual(entry.exam_session.end_date.isoformat(), "2027-01-15")

    def test_timetable_template_has_msbte_columns(self):
        request = self.factory.get(
            "/api/examinations/timetable/import-excel/"
        )
        force_authenticate(request, user=self.user)
        response = TimetableExcelImportAPIView.as_view()(request)

        self.assertEqual(response.status_code, 200)
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        headers = next(
            workbook["MSBTE Timetable"].iter_rows(values_only=True)
        )
        self.assertEqual(
            headers[:4],
            ("Subject Code", "Exam Date", "Start Time", "End Time"),
        )
        self.assertNotIn("Exam Mode", headers)
        instructions = " ".join(
            str(row[0])
            for row in workbook["Instructions"].iter_rows(values_only=True)
            if row[0]
        )
        self.assertIn("Choose Timetable import for written exams", instructions)
        self.assertIn("Online Exam TT import for online exams", instructions)

    def test_xlsx_import_accepts_excel_date_and_time_cells(self):
        response = self.import_xlsx([
            ["Subject Code", "Exam Date", "Start Time", "End Time", "Session", "Academic Year"],
            ["ME401", datetime(2026, 11, 15), time(9), time(12), "Winter", "2026-27"],
        ])

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["added"], 1)
        entry = ExamTimetableEntry.objects.get()
        self.assertEqual(entry.exam_date.isoformat(), "2026-11-15")
        self.assertEqual(str(entry.start_time), "09:00:00")

    def test_msbte_xlsx_import_finds_headers_after_title_rows(self):
        response = self.import_xlsx([
            ["MAHARASHTRA STATE BOARD OF TECHNICAL EDUCATION"],
            ["Winter Examination"],
            ["Paper Code", "Date of Exam", "From", "To"],
            ["ME401", datetime(2027, 1, 15), time(9), time(12)],
        ])

        self.assertEqual(response.status_code, 200, response.data)
        entry = ExamTimetableEntry.objects.get()
        self.assertEqual(entry.subject, self.subject)
        self.assertEqual(entry.exam_session.session_name, "MSBTE")

    def test_invalid_row_rejects_entire_file_without_writes(self):
        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Session,Academic Year\n"
            "ME401,15/11/2026,09:00,12:00,Winter,2026-27\n"
            "UNKNOWN,16/11/2026,09:00,12:00,Winter,2026-27\n"
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["skipped"], 1)
        self.assertEqual(ExamTimetableEntry.objects.count(), 0)

    def test_online_exam_requires_explicit_reliever_choice(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
        )
        serializer = ExamTimetableEntrySerializer(
            entry,
            data={"exam_mode": "ONLINE"},
            partial=True,
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("reliever_required", serializer.errors)

    def test_online_exam_can_be_saved_with_reliever_declined(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
        )
        serializer = ExamTimetableEntrySerializer(
            entry,
            data={
                "exam_mode": "ONLINE",
                "reliever_required": False,
            },
            partial=True,
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        saved = serializer.save()
        self.assertEqual(saved.exam_mode, "ONLINE")
        self.assertFalse(saved.reliever_required)

    def test_timetable_exposes_subject_department_and_semester_for_allocation(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
        )

        data = ExamTimetableEntrySerializer(entry).data

        self.assertEqual(data["subject_department"], self.department.pk)
        self.assertEqual(data["subject_semester"], self.semester.pk)

    def test_timetable_returns_student_reporting_30_minutes_before_start(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="10:00",
            end_time="13:00",
            faculty_reporting_time="08:30",
        )

        data = ExamTimetableEntrySerializer(entry).data

        self.assertEqual(str(data["student_reporting_time"]), "09:30:00")
        self.assertEqual(data["faculty_reporting_time"], "08:30")

    def test_online_lab_allocation_reports_usable_pc_seats(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            exam_mode="ONLINE",
            reliever_required=False,
        )
        campus = Campus.objects.create(campus_name="Online Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="Lab Block",
            block_code="LAB",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        room = Room.objects.create(
            floor=floor,
            room_number="LAB-1",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=8,
            computer_count=4,
            internet_available=True,
        )
        allocation = ExamRoomAllocation.objects.create(
            timetable_entry=entry,
            room=room,
            student_count=1,
        )

        data = ExamRoomAllocationSerializer(allocation).data

        self.assertEqual(data["computer_count"], 4)
        self.assertEqual(data["student_count"], 4)

    def test_room_allocations_are_not_visible_to_students_or_faculty(self):
        for username, role in (
            ("room-allocation-student", UserProfile.Role.STUDENT),
            ("room-allocation-faculty", UserProfile.Role.FACULTY),
        ):
            with self.subTest(role=role):
                user = User.objects.create_user(username=username)
                UserProfile.objects.create(user=user, role=role)
                request = self.factory.get(
                    "/api/examinations/room-allocations/"
                )
                force_authenticate(request, user=user)
                response = ExamRoomAllocationViewSet.as_view(
                    {"get": "list"}
                )(request)

                self.assertEqual(response.status_code, 403)

    def test_room_allocations_remain_visible_to_exam_management(self):
        request = self.factory.get(
            "/api/examinations/room-allocations/"
        )
        force_authenticate(request, user=self.user)
        response = ExamRoomAllocationViewSet.as_view(
            {"get": "list"}
        )(request)

        self.assertEqual(response.status_code, 200)

    def test_import_updates_matching_entry_without_erasing_reporting_time(self):
        entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date="2026-11-15",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
            exam_type="University",
        )

        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time,Session,Academic Year\n"
            "ME401,15/11/2026,10:00,13:00,Winter,2026-27\n"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["updated"], 1)
        self.assertEqual(ExamTimetableEntry.objects.count(), 1)
        entry.refresh_from_db()
        self.assertEqual(str(entry.start_time), "10:00:00")
        self.assertEqual(str(entry.reporting_time), "08:30:00")
        self.assertEqual(entry.exam_type, "University")

    def test_ambiguous_session_requires_session_and_year(self):
        ExamSession.objects.create(
            session_name="Summer",
            academic_year="2026-27",
            start_date="2026-11-01",
            end_date="2026-11-30",
        )

        response = self.import_csv(
            "Subject Code,Exam Date,Start Time,End Time\n"
            "ME401,15/11/2026,09:00,12:00\n"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("ambiguous", response.data["errors"][0]["error"])
        self.assertEqual(ExamTimetableEntry.objects.count(), 0)
