from pathlib import Path
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db.utils import ProgrammingError
from django.test import RequestFactory, TestCase
from rest_framework.test import force_authenticate

from allocation.models import AllocationRun, StudentSeatAllocation
from duty_management.models import DutyAssignment
from examinations.models import ExamSession, ExamTimetableEntry
from faculty.models import Faculty, Subject
from locations.models import Block, Campus, Floor, Room

from reports.views import (
    GenerateExamReportAPIView,
    ReportDraftAPIView,
    _get_workbook_sheet_title,
)
from reports.templates import ALL_REPORT_TEMPLATES
from students.models import Department, Semester, Student


class TimetableReportFlowTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="ME",
            department_name="Mechanical",
        )
        self.semester = Semester.objects.create(
            semester_number=4,
            academic_year="2026-27",
        )
        subject = Subject.objects.create(
            subject_code="ME401",
            subject_name="Applied Mechanics",
            department=self.department,
            semester=self.semester,
        )
        session = ExamSession.objects.create(
            session_name="Winter",
            academic_year="2026-27",
            start_date="2026-10-01",
            end_date="2026-12-31",
        )
        self.timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date="2026-11-01",
            start_time="09:00",
            end_time="12:00",
        )

        campus = Campus.objects.create(campus_name="Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="A",
            block_code="A",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        self.room = Room.objects.create(
            floor=floor,
            room_number="101",
            capacity=4,
        )
        self.student = Student.objects.create(
            enrollment_number="ENR-1",
            seat_number="MSBTE-1",
            first_name="Actual",
            last_name="Student",
            department=self.department,
            semester=self.semester,
        )
        self.user = get_user_model().objects.create_user(
            username="coordinator",
            password="unused",
            is_staff=True,
        )
        self.factory = RequestFactory()

    def request_report(self, report_type="BENCH_ARRANGEMENT", output_format="json"):
        data = {
            "report_type": report_type,
            "timetable_entry_id": self.timetable_entry.pk,
        }
        if output_format:
            data["output_format"] = output_format
        request = self.factory.post(
            "/api/reports/generate/",
            data,
            content_type="application/json",
        )
        force_authenticate(request, user=self.user)
        response = GenerateExamReportAPIView.as_view()(request)
        if hasattr(response, "render"):
            response.render()
        return response

    def request_report_catalog(self):
        request = self.factory.get("/api/reports/generate/")
        force_authenticate(request, user=self.user)
        response = GenerateExamReportAPIView.as_view()(request)
        if hasattr(response, "render"):
            response.render()
        return response

    def save_report_draft(self, report_type, content):
        request = self.factory.put(
            "/api/reports/drafts/",
            {
                "timetable_entry_id": self.timetable_entry.pk,
                "report_type": report_type,
                "content": content,
            },
            content_type="application/json",
        )
        force_authenticate(request, user=self.user)
        response = ReportDraftAPIView.as_view()(request)
        if hasattr(response, "render"):
            response.render()
        return response

    def test_report_draft_is_saved_and_applied_when_report_is_reopened(self):
        content = {
            "title": "Edited packet register",
            "metadata": [["Exam", "Manually corrected exam"]],
            "columns": ["Edited heading"],
            "rows": [["Edited value"]],
            "table_width": 80,
        }

        response = self.save_report_draft(
            "record_question_paper_packets",
            content,
        )

        self.assertEqual(response.status_code, 200)
        preview = self.request_report("record_question_paper_packets")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data["title"], content["title"])
        self.assertEqual(preview.data["metadata"], content["metadata"])
        self.assertEqual(preview.data["columns"], content["columns"])
        self.assertEqual(preview.data["rows"], content["rows"])
        self.assertEqual(preview.data["table_width"], content["table_width"])

    def test_official_form_draft_is_returned_for_reopening(self):
        document = {
            "paragraphs": ["Changed printed header"],
            "tables": [[["Edited row"]]],
        }
        response = self.save_report_draft(
            "all_packing_slips_1",
            {"document": document},
        )

        self.assertEqual(response.status_code, 200)
        preview = self.request_report("all_packing_slips_1")
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.data["saved_document"], document)

    def test_catalog_lists_every_archive_form(self):
        response = self.request_report_catalog()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 41)
        self.assertEqual(len({item["source"] for item in response.data}), 41)
        templates_directory = (
            Path(__file__).resolve().parents[2]
            / "frontend"
            / "public"
            / "report-templates"
        )
        self.assertTrue(
            all(
                (templates_directory / template["source"]).is_file()
                for template in ALL_REPORT_TEMPLATES
            )
        )
        self.assertIn(
            "1 Day DAILY IMP Format/Supplement FormatS.docx",
            {item["source"] for item in response.data},
        )

    def test_every_catalog_report_opens_with_its_matching_title_and_source(self):
        catalog = self.request_report_catalog()
        self.assertEqual(catalog.status_code, 200)
        templates_by_id = {item["id"]: item for item in catalog.data}

        for template in ALL_REPORT_TEMPLATES:
            with self.subTest(report=template["id"]):
                response = self.request_report(template["id"])
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["title"], template["title"])
                self.assertEqual(
                    response.data["source_template"],
                    template["source"],
                )
                self.assertEqual(
                    response.data["template_id"],
                    template["id"].upper(),
                )
                self.assertEqual(
                    templates_by_id[template["id"]]["source"],
                    template["source"],
                )

    def test_report_titles_are_sanitized_for_excel_sheet_names(self):
        response = self.request_report("present_absent_blockwise")

        self.assertEqual(response.status_code, 200)
        sheet_title = _get_workbook_sheet_title(response.data["title"])
        self.assertLessEqual(len(sheet_title), 31)
        self.assertFalse(any(char in sheet_title for char in r'\\/*?:[]'))

    def test_generic_college_template_preview_is_available_before_allocation(self):
        response = self.request_report("record_question_paper_packets")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["title"], "Record of Question Paper Packets")
        self.assertEqual(
            response.data["columns"],
            [
                "Sr. No.",
                "Master Code",
                "Subject Abbreviation",
                "Question Paper Code",
                "Question Papers",
            ],
        )
        self.assertEqual(response.data["rows"][0][0], 1)
        self.assertEqual(response.data["rows"][0][1], "")
        self.assertEqual(
            response.data["metadata"][3][:2],
            ["Examination", "Winter 2026-27"],
        )

    def test_question_packet_receipt_formats_keep_packet_details_for_manual_entry(self):
        for report_type, source in (
            (
                "format_03a_packet_receipt",
                "1st day All Format/Format 3A.docx",
            ),
            (
                "format_03a_caps_packet_receipt",
                "1st day All Format/FORMAT NO. 3A.docx",
            ),
        ):
            with self.subTest(report_type=report_type):
                response = self.request_report(report_type)

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["source_template"], source)
                self.assertEqual(
                    response.data["columns"],
                    [
                        "Sr. No.",
                        "Date",
                        "Session",
                        "Time of Opening",
                        "Content as per label on bundle",
                        "Actual content in the bundle",
                        "Remark",
                    ],
                )
                self.assertEqual(
                    response.data["rows"][0],
                    [1, "01-11-2026", "Morning", "", "", "", ""],
                )

    def test_format_03_annexure_g_uses_real_exam_date_and_day(self):
        response = self.request_report("format_03_annexure_g")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["source_template"],
            "1st day All Format/FORMAT NO -03.docx",
        )
        self.assertEqual(response.data["template_data"]["examination"], "Winter 2026-27")
        self.assertEqual(response.data["template_data"]["exam_day"], "Sunday")
        self.assertEqual(response.data["template_data"]["exam_date"], "01-11-2026")

    @patch(
        "reports.views.ReportDraft.objects.filter",
        side_effect=ProgrammingError(
            1146,
            "Table 'smart_exam_management.reports_reportdraft' doesn't exist",
        ),
    )
    def test_report_generation_still_works_without_draft_migration(self, _filter):
        response = self.request_report("record_question_paper_packets")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["title"], "Record of Question Paper Packets")
        self.assertIn("migrate reports", response.data["draft_storage_warning"])

    @patch(
        "reports.views.ReportDraft.objects.update_or_create",
        side_effect=ProgrammingError(
            1146,
            "Table 'smart_exam_management.reports_reportdraft' doesn't exist",
        ),
    )
    def test_saving_draft_without_migration_returns_actionable_error(self, _save):
        response = self.save_report_draft(
            "record_question_paper_packets",
            {"metadata": []},
        )

        self.assertEqual(response.status_code, 503)
        self.assertIn("migrate reports", response.data["detail"])

    def test_packing_slip_versions_use_selected_exam_values(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="",
            room=self.room,
            seat_number="3",
        )
        faculty = Faculty.objects.create(
            employee_id="ME-PACKING-1",
            first_name="Supervisor",
            last_name="Faculty",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
        )
        expected_data = {
            "examination": "Winter 2026-27",
            "exam_date": "01-11-2026",
            "exam_day": "",
            "session": "Morning",
            "subject": "Applied Mechanics",
            "subject_code": "ME401",
            "course": "",
            "center_name": "",
            "center_code": "",
            "exam_time": "09:00 - 12:00",
            "reporting_time": "08:30",
            "student_reporting_time": "08:30",
            "faculty_reporting_time": "",
            "student_seats": ["MSBTE-1"],
            "candidate_count": 1,
            "rooms": "101",
            "blocks": "A",
            "supervisors": "Supervisor Faculty",
            "department": "Mechanical",
        }
        for report_type in ("all_packing_slips_1", "all_packing_slips_2"):
            with self.subTest(report_type=report_type):
                response = self.request_report(report_type)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["template_data"], expected_data)

    def test_generic_template_uses_student_seat_when_official_seat_is_empty(self):
        run = AllocationRun.objects.create(
            name="ME401 supplement allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="",
            room=self.room,
            seat_number="3",
        )

        for report_type in (
            "supplement_format_s_2022",
            "supplement_format_s_2025",
            "supplement_format_s_2026",
            "supplement_format_s_2022_daily",
            "supplement_format_w_2025",
        ):
            with self.subTest(report_type=report_type):
                response = self.request_report(report_type)

                self.assertEqual(response.status_code, 200)
                seat_column = response.data["columns"].index(
                    "Candidate Exam Seat Number"
                )
                self.assertEqual(
                    response.data["rows"][0][seat_column],
                    self.student.seat_number,
                    msg=(
                        f"columns={response.data['columns']!r}; "
                        f"row={response.data['rows'][0]!r}"
                    ),
                )

    def test_attendance_form_uses_only_allocated_candidate_seat_numbers(self):
        run = AllocationRun.objects.create(
            name="ME401 attendance allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="EXAM-1001",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report("attendance_report_format_5")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["source_template"],
            "1st day All Format/ATTENDANCE REPORT.docx",
        )
        self.assertEqual(
            response.data["template_data"]["student_seats"],
            ["EXAM-1001"],
        )
        self.assertEqual(response.data["template_data"]["candidate_count"], 1)

    def test_supervisor_form_data_is_separated_by_assigned_room(self):
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            capacity=4,
        )
        second_student = Student.objects.create(
            enrollment_number="ENR-2",
            seat_number="MSBTE-2",
            first_name="Second",
            last_name="Student",
            department=self.department,
            semester=self.semester,
        )
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="1",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=second_student,
            official_seat_number="MSBTE-2",
            room=second_room,
            seat_number="1",
        )
        first_supervisor = Faculty.objects.create(
            employee_id="ME-SUP-1",
            first_name="First",
            last_name="Supervisor",
            department=self.department,
        )
        second_supervisor = Faculty.objects.create(
            employee_id="ME-SUP-2",
            first_name="Second",
            last_name="Supervisor",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=first_supervisor,
            duty_type="SUPERVISOR",
            room=self.room,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=second_supervisor,
            duty_type="SUPERVISOR",
            room=second_room,
        )

        response = self.request_report("supervisor_report_day_one")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["source_template"],
            "1st day All Format/SUPERVISOR REPORT.docx",
        )
        room_reports = response.data["template_data"]["room_reports"]
        self.assertEqual(len(room_reports), 2)
        self.assertEqual(room_reports[0]["room"], "101")
        self.assertEqual(room_reports[0]["supervisors"], "First Supervisor")
        self.assertEqual(room_reports[0]["student_seats"], ["MSBTE-1"])
        self.assertEqual(room_reports[1]["room"], "102")
        self.assertEqual(room_reports[1]["supervisors"], "Second Supervisor")
        self.assertEqual(room_reports[1]["student_seats"], ["MSBTE-2"])
        self.assertTrue(response.data["template_data"]["course"])
        self.assertEqual(response.data["template_data"]["exam_day"], "Sunday")

    def test_faculty_duty_report_shows_names_and_roving_reliever_area(self):
        supervisor = Faculty.objects.create(
            employee_id="ME-DUTY-1",
            first_name="Asha",
            last_name="Kulkarni",
            department=self.department,
        )
        reliever = Faculty.objects.create(
            employee_id="ME-DUTY-2",
            first_name="Ravi",
            last_name="Desai",
            department=self.department,
        )
        former_supervisor = Faculty.objects.create(
            employee_id="ME-DUTY-3",
            first_name="Former",
            last_name="Supervisor",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=supervisor,
            duty_type="SUPERVISOR",
            room=self.room,
            status="REPORTED",
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=reliever,
            duty_type="RELIEVER",
            status="ASSIGNED",
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=former_supervisor,
            duty_type="SUPERVISOR",
            room=self.room,
            status="REPLACED",
        )

        response = self.request_report("FACULTY_DUTY")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["columns"][4], "Room / duty area")
        self.assertEqual(len(response.data["rows"]), 2)
        self.assertEqual(response.data["rows"][0][0], "01-11-2026")
        self.assertEqual(response.data["rows"][0][5:7], ["ME-DUTY-1", "Asha Kulkarni"])
        self.assertEqual(response.data["rows"][0][4], "101")
        self.assertEqual(response.data["rows"][0][8:10], ["Supervisor", "Reported"])
        self.assertEqual(response.data["rows"][1][4], "All allocated rooms (roving)")
        self.assertEqual(response.data["rows"][1][5:7], ["ME-DUTY-2", "Ravi Desai"])

    def test_faculty_duty_report_ignores_saved_draft_from_legacy_layout(self):
        supervisor = Faculty.objects.create(
            employee_id="ME-DUTY-4",
            first_name="Asha",
            last_name="Kulkarni",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=supervisor,
            duty_type="SUPERVISOR",
            room=self.room,
            status="REPORTED",
        )
        self.save_report_draft(
            "FACULTY_DUTY",
            {
                "columns": [
                    "Exam date",
                    "Session",
                    "Subject code",
                    "Subject",
                    "Room",
                    "Faculty ID",
                    "Faculty",
                    "Department",
                    "Duty type",
                    "Duty status",
                ],
                "rows": [["2026-10-05", "Morning", "SE501", "Old subject"]],
            },
        )

        response = self.request_report("FACULTY_DUTY")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["columns"][4], "Room / duty area")
        self.assertEqual(response.data["rows"][0][0], "01-11-2026")
        self.assertEqual(response.data["rows"][0][5:7], ["ME-DUTY-4", "Asha Kulkarni"])
        self.assertIn("older Faculty Duty Report draft", response.data["draft_storage_warning"])

    def test_report_course_falls_back_to_semester_when_course_contains_academic_year(self):
        self.student.course_code = "2026-27"
        self.student.save(update_fields=["course_code"])
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report("FACULTY_DUTY")

        self.assertEqual(response.status_code, 200)
        course_row = next(
            row for row in response.data["metadata"]
            if row and row[0] == "Course / Semester"
        )
        self.assertEqual(course_row[1], "Semester 4")

    def test_report_preview_is_available_before_allocation(self):
        response = self.request_report()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["columns"][0], "Exam date")
        self.assertEqual(len(response.data["rows"]), 8)
        self.assertTrue(all(not any(row) for row in response.data["rows"]))

    def test_report_endpoint_does_not_export_xlsx(self):
        response = self.request_report(output_format="xlsx")

        self.assertEqual(response.status_code, 400)
        self.assertIn("printed as PDF", response.data["detail"])

    def test_empty_format_five_preview_shows_all_template_rows(self):
        response = self.request_report("STUDENT_ATTENDANCE")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["columns"],
            [
                "Sr. No.",
                "Examination Seat No.",
                "Sr. Number of Answer Book",
                "Sr. Number/s of Supplements issued",
                "Signature of the examinee",
            ],
        )
        self.assertEqual(len(response.data["rows"]), 30)
        self.assertEqual(response.data["rows"][0][0], 1)
        self.assertTrue(
            all(not any(row[1:]) for row in response.data["rows"])
        )

    def test_empty_completed_allocation_keeps_printable_report_template(self):
        AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )

        response = self.request_report()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["columns"][0], "Exam date")
        self.assertEqual(len(response.data["rows"]), 8)

    def test_duty_report_preview_is_available_before_duty_generation(self):
        response = self.request_report(
            "BLOCK_WISE",
            output_format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Supervisor Name", response.data["columns"])
        self.assertEqual(len(response.data["rows"]), 8)
        self.assertTrue(
            all(not any(row) for row in response.data["rows"])
        )

    def test_blockwise_report_keeps_signature_cells_blank(self):
        faculty = Faculty.objects.create(
            employee_id="ME-BLOCKWISE-1",
            first_name="Supervisor",
            last_name="Faculty",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
        )

        response = self.request_report("BLOCK_WISE")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["rows"][0][2],
            "ME-BLOCKWISE-1 - Supervisor Faculty",
        )
        self.assertEqual(response.data["rows"][0][3], "")
        self.assertEqual(response.data["rows"][0][5], "")

    def test_relieving_report_uses_the_college_form_columns_and_blank_rows(self):
        response = self.request_report("RELIEVING_REPORT")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.data["columns"],
            [
                "Block No.",
                "Name of Supervisor",
                "Time Out",
                "Time In",
                "Sign Of Supervisor",
            ],
        )
        self.assertEqual(len(response.data["rows"]), 12)

    def test_report_contains_saved_allocation_values(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
            seat_layout="ZIGZAG",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report()

        self.assertEqual(response.status_code, 200)
        values = [
            value
            for row in [
                *response.data["metadata"],
                response.data["columns"],
                *response.data["rows"],
            ]
            for value in row
        ]
        self.assertIn("MSBTE-1", values)
        self.assertIn("Winter 2026-27", values)
        self.assertTrue(
            any("09:00 to 12:00" in str(value) for value in values)
        )
        self.assertNotIn("Experimental ML suitability estimate", values)
        self.assertTrue(
            any(
                value and "Actual Student" in str(value)
                for value in values
            )
        )
        self.assertNotIn("Sample Student", values)

    def test_attendance_report_numbers_students_from_one(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report("STUDENT_ATTENDANCE")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["rows"][0][0], 1)
        self.assertEqual(response.data["rows"][0][1], "MSBTE-1")

    def test_faculty_duty_report_does_not_require_student_allocation(self):
        faculty = Faculty.objects.create(
            employee_id="ME-REPORT-1",
            first_name="Duty",
            last_name="Faculty",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
        )

        response = self.request_report("FACULTY_DUTY")

        self.assertEqual(response.status_code, 200)
        values = [
            value
            for row in [
                *response.data["metadata"],
                response.data["columns"],
                *response.data["rows"],
            ]
            for value in row
        ]
        self.assertTrue(any("Duty Faculty" in str(value) for value in values))

    def test_report_preview_returns_headers_and_rows(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report(
            "STUDENT_ATTENDANCE",
            output_format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Examination Seat No.", response.data["columns"])
        self.assertEqual(response.data["rows"][0][1], "MSBTE-1")
        self.assertEqual(
            response.data["metadata"][4][:2],
            [
                "Name Of The Exam Center",
                "",
            ],
        )
        self.assertTrue(response.data["filename"].endswith(".pdf"))

    def test_complete_exam_report_is_available_before_allocation(self):
        response = self.request_report("COMPLETE_EXAM")

        self.assertEqual(response.status_code, 200)
        values = [
            value
            for row in [
                *response.data["metadata"],
                response.data["columns"],
                *response.data["rows"],
            ]
            for value in row
        ]
        self.assertIn("ME401", values)

    def test_gate_chart_uses_saved_room_and_seat_data(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report("GATE_CHART", output_format="json")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Block No", response.data["columns"])
        self.assertEqual(response.data["rows"][0][7], "MSBTE-1")
        self.assertEqual(response.data["rows"][0][8], 1)

    def test_present_absent_report_matches_college_summary_fields(self):
        run = AllocationRun.objects.create(
            name="ME401 allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=self.student,
            official_seat_number="MSBTE-1",
            room=self.room,
            seat_number="3",
        )

        response = self.request_report("PRESENT_ABSENT", output_format="json")

        self.assertEqual(response.status_code, 200)
        self.assertIn("Total No. as per Marksheet", response.data["columns"])
        self.assertIn("Seat Nos. of Absent Candidates", response.data["columns"])
        self.assertEqual(len(response.data["columns"]), 11)
        self.assertEqual(
            response.data["column_groups"][6:8],
            [
                {
                    "label": "Additional Candidates Allowed by the Institute",
                    "span": 2,
                },
                {
                    "label": (
                        "Candidate Absent (Computerised Seat Nos. & "
                        "Additional Seat Nos.)"
                    ),
                    "span": 2,
                },
            ],
        )
        self.assertEqual(response.data["rows"][0][5], "")
