import json
import logging
import re

from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone
from openpyxl import Workbook
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from allocation.models import AllocationRun, StudentSeatAllocation
from duty_management.models import DutyAssignment
from examinations.models import ExamTimetableEntry
from examinations.serializers import calculate_student_reporting_time
from faculty.models import Faculty
from reports.models import ReportDraft
from reports.templates import ALL_REPORT_TEMPLATES


logger = logging.getLogger(__name__)
REPORT_DRAFT_MIGRATION_MESSAGE = (
    "Saved report drafts are unavailable because the reports database migration "
    "has not been applied. Run `python manage.py migrate reports`."
)


def _is_missing_report_draft_table(error):
    message = str(error).casefold()
    return (
        isinstance(error, (OperationalError, ProgrammingError))
        and (
            (error.args and error.args[0] == 1146)
            or (
                "reports_reportdraft" in message
                and ("doesn't exist" in message or "no such table" in message)
            )
        )
    )


def _load_report_draft(entry, report_type):
    try:
        return ReportDraft.objects.filter(
            timetable_entry=entry,
            report_type=report_type,
        ).first(), False
    except (OperationalError, ProgrammingError) as error:
        if not _is_missing_report_draft_table(error):
            raise
        logger.error("%s Database error: %s", REPORT_DRAFT_MIGRATION_MESSAGE, error)
        return None, True


EXAM_CENTER_NAME = ""
EXAM_CENTER_CODE = ""
REPORT_TITLES = {
    "STUDENT_ATTENDANCE": "ATTENDANCE REPORT · FORMAT No. 5",
    "PRESENT_ABSENT": "ATTENDANCE REPORT · B",
    "BENCH_ARRANGEMENT": "BENCH ARRANGEMENT",
    "BLOCK_WISE": "BLOCKWISE SUPERVISOR ALLOCATION REPORT",
    "SUPERVISOR_REPORT": "SUPERVISOR REPORT",
    "GATE_CHART": "GATE CHART",
    "FACULTY_DUTY": "FACULTY DUTY REPORT",
    "DEPARTMENT_WISE": "DEPARTMENT-WISE DUTY SUMMARY",
    "CLASSROOM": "CLASSROOM ALLOCATION",
    "COMPLETE_EXAM": "COMPLETE EXAM REPORT",
    "RELIEVING_REPORT": "RELIEVING REPORT",
}
REPORT_TEMPLATE_BY_ID = {
    template["id"].upper(): template for template in ALL_REPORT_TEMPLATES
}
LEGACY_FACULTY_DUTY_COLUMNS = [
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
]
REPORT_TITLES.update({
    template_id: template["title"]
    for template_id, template in REPORT_TEMPLATE_BY_ID.items()
})


def _get_workbook_sheet_title(title):
    cleaned_title = re.sub(r'[\\/*?:\[\]]', "-", str(title or "Report"))
    cleaned_title = cleaned_title.strip("'")[:31]
    return cleaned_title or "Report"


class GenerateExamReportAPIView(APIView):
    """Build a college-format report preview from saved exam records."""

    permission_classes = [IsAuthenticated]

    REPORT_TYPES = {
        "FACULTY_DUTY",
        "BLOCK_WISE",
        "DEPARTMENT_WISE",
        "CLASSROOM",
        "COMPLETE_EXAM",
        "STUDENT_ATTENDANCE",
        "BENCH_ARRANGEMENT",
        "SUPERVISOR_REPORT",
        "GATE_CHART",
        "PRESENT_ABSENT",
        "RELIEVING_REPORT",
    } | set(REPORT_TEMPLATE_BY_ID)

    def get(self, request):
        if not self._is_coordinator(request.user):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(ALL_REPORT_TEMPLATES)

    def post(self, request):
        if not self._is_coordinator(request.user):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        requested_report_type = str(
            request.data.get("report_type", "")
        ).upper()

        if requested_report_type not in self.REPORT_TYPES:
            return Response(
                {"detail": "Choose a supported report type."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        template = REPORT_TEMPLATE_BY_ID.get(requested_report_type)
        report_type = (
            template.get("render_as", requested_report_type)
            if template
            else requested_report_type
        )

        output_format = str(
            request.data.get("output_format", "json")
        ).casefold()
        if output_format != "json":
            return Response(
                {"detail": "Reports are previewed in the page and printed as PDF."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        entries = ExamTimetableEntry.objects.select_related(
            "exam_session",
            "subject",
            "subject__department",
        ).order_by("exam_date", "start_time")

        timetable_entry_id = request.data.get("timetable_entry_id")
        if not timetable_entry_id:
            return Response(
                {"detail": "Select a timetable entry to generate its report."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            entry = entries.get(pk=timetable_entry_id)
        except (ExamTimetableEntry.DoesNotExist, ValueError, TypeError):
            return Response(
                {"detail": "The selected timetable entry was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        entries = [entry]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = _get_workbook_sheet_title(
            REPORT_TITLES[requested_report_type]
        )

        self._add_report_metadata(sheet, report_type, entry)

        if template and not template.get("render_as"):
            sheet.append(template["columns"])
            self._add_template_data_rows(sheet, template, entry)
        elif report_type == "FACULTY_DUTY":
            self._add_faculty_duty_report(sheet, entries)
        elif report_type == "DEPARTMENT_WISE":
            self._add_department_report(sheet, entries)
        elif report_type == "CLASSROOM":
            self._add_classroom_report(sheet, entries)
        elif report_type == "BLOCK_WISE":
            self._add_block_report(sheet, entries)
        elif report_type == "STUDENT_ATTENDANCE":
            self._add_student_attendance_report(sheet, entries)
        elif report_type == "BENCH_ARRANGEMENT":
            self._add_bench_arrangement_report(sheet, entries)
        elif report_type == "SUPERVISOR_REPORT":
            self._add_supervisor_report(sheet, entries)
        elif report_type == "GATE_CHART":
            self._add_gate_chart(sheet, entries)
        elif report_type == "PRESENT_ABSENT":
            self._add_present_absent_report(sheet, entries)
        elif report_type == "RELIEVING_REPORT":
            self._add_relieving_report(sheet, entries)
        else:
            self._add_complete_exam_report(sheet, entries)

        if sheet.max_row == 10 and report_type != "COMPLETE_EXAM":
            blank_rows = 12 if report_type == "RELIEVING_REPORT" else 8
            for _ in range(blank_rows):
                sheet.append([""] * sheet.max_column)

        column_count = sheet.max_column
        while column_count and sheet.cell(row=10, column=column_count).value is None:
            column_count -= 1

        column_groups = (
            [
                {"label": "Sr. No.", "span": 1, "row_span": 2},
                {"label": "Course Year Master", "span": 1, "row_span": 2},
                {"label": "Subject Abbreviation", "span": 1, "row_span": 2},
                {"label": "TR / OR / PR / TW / SW / TH", "span": 1, "row_span": 2},
                {"label": "Date of Exam", "span": 1, "row_span": 2},
                {"label": "Total No. as per Marksheet", "span": 1, "row_span": 2},
                {
                    "label": "Additional Candidates Allowed by the Institute",
                    "span": 2,
                },
                {
                    "label": "Candidate Absent (Computerised Seat Nos. & Additional Seat Nos.)",
                    "span": 2,
                },
                {"label": "Total Candidates Present", "span": 1, "row_span": 2},
            ]
            if report_type == "PRESENT_ABSENT"
            else None
        )
        course_label = self._course_label(entry)
        course_code = (
            course_label
            if course_label not in {
                str(entry.subject.semester),
                entry.exam_session.academic_year,
            }
            and not course_label.startswith("Semester ")
            else ""
        )
        allocated_seats = list(self._student_allocations([entry]))
        duties = list(
            DutyAssignment.objects.filter(
                timetable_entry=entry,
                status__in=["ASSIGNED", "REPORTED"],
            )
            .select_related("faculty", "room")
            .order_by("duty_type", "faculty__employee_id")
        )
        room_names = sorted({
            allocation.room.room_number
            for allocation in allocated_seats
            if allocation.room_id
        } | {
            duty.room.room_number
            for duty in duties
            if duty.room_id
        })
        block_names = sorted({
            allocation.room.floor.block.block_name
            for allocation in allocated_seats
            if allocation.room_id
        } | {
            duty.room.floor.block.block_name
            for duty in duties
            if duty.room_id
        })
        supervisors = sorted({
            " ".join(
                value
                for value in (
                    duty.faculty.first_name,
                    duty.faculty.last_name,
                )
                if value
            )
            for duty in duties
            if duty.duty_type == "SUPERVISOR"
        })
        supervisor_room_reports = []
        if report_type == "SUPERVISOR_REPORT":
            room_reports = {}
            for allocation in allocated_seats:
                if not allocation.room_id:
                    continue
                room_report = room_reports.setdefault(
                    allocation.room_id,
                    {
                        "room": allocation.room.room_number,
                        "block": allocation.room.floor.block.block_name,
                        "supervisors": set(),
                        "student_seats": [],
                        "candidate_count": 0,
                    },
                )
                room_report["candidate_count"] += 1
                seat_number = (
                    allocation.official_seat_number
                    or allocation.student.seat_number
                )
                if seat_number:
                    room_report["student_seats"].append(str(seat_number))

            for duty in duties:
                if (
                    duty.duty_type != "SUPERVISOR"
                    or not duty.room_id
                ):
                    continue
                room_report = room_reports.setdefault(
                    duty.room_id,
                    {
                        "room": duty.room.room_number,
                        "block": duty.room.floor.block.block_name,
                        "supervisors": set(),
                        "student_seats": [],
                        "candidate_count": 0,
                    },
                )
                supervisor_name = " ".join(
                    value
                    for value in (
                        duty.faculty.first_name,
                        duty.faculty.last_name,
                    )
                    if value
                )
                if supervisor_name:
                    room_report["supervisors"].add(supervisor_name)

            supervisor_room_reports = [
                {
                    **room_report,
                    "supervisors": ", ".join(sorted(room_report["supervisors"])),
                    "seat_range": (
                        room_report["student_seats"][0]
                        if len(room_report["student_seats"]) == 1
                        else (
                            f"{room_report['student_seats'][0]} - "
                            f"{room_report['student_seats'][-1]}"
                            if room_report["student_seats"]
                            else ""
                        )
                    ),
                }
                for room_report in sorted(
                    room_reports.values(),
                    key=lambda item: (item["block"], item["room"]),
                )
            ]

        response_data = {
            "report_type": report_type,
            "timetable_entry_id": entry.pk,
            "template_id": requested_report_type if template else None,
            "title": REPORT_TITLES[requested_report_type],
            "source_template": template["source"] if template else None,
            "template_data": {
                "examination": (
                    f"{entry.exam_session.session_name} "
                    f"{entry.exam_session.academic_year}"
                ),
                "exam_date": entry.exam_date.strftime("%d-%m-%Y"),
                "exam_day": (
                    entry.exam_date.strftime("%A")
                    if report_type == "SUPERVISOR_REPORT"
                    or requested_report_type == "FORMAT_03_ANNEXURE_G"
                    else ""
                ),
                "session": self._session_name(entry),
                "subject": entry.subject.subject_name,
                "subject_code": entry.subject.subject_code,
                "course": (
                    course_code or course_label
                    if report_type == "SUPERVISOR_REPORT"
                    else course_code
                ),
                "center_name": EXAM_CENTER_NAME,
                "center_code": EXAM_CENTER_CODE,
                "exam_time": (
                    f"{entry.start_time.strftime('%H:%M')} - "
                    f"{entry.end_time.strftime('%H:%M')}"
                ),
                "reporting_time": (
                    calculate_student_reporting_time(
                        entry.start_time
                    ).strftime("%H:%M")
                ),
                "student_reporting_time": (
                    calculate_student_reporting_time(
                        entry.start_time
                    ).strftime("%H:%M")
                ),
                "faculty_reporting_time": (
                    entry.faculty_reporting_time.strftime("%H:%M")
                    if entry.faculty_reporting_time
                    else ""
                ),
                "student_seats": [
                    (
                        allocation.official_seat_number
                        or allocation.student.seat_number
                    )
                    for allocation in allocated_seats
                    if allocation.official_seat_number or allocation.student.seat_number
                ],
                "candidate_count": len(allocated_seats),
                "rooms": ", ".join(room_names),
                "blocks": ", ".join(block_names),
                "supervisors": ", ".join(supervisors),
                "department": entry.subject.department.department_name,
                **(
                    {"room_reports": supervisor_room_reports}
                    if report_type == "SUPERVISOR_REPORT"
                    else {}
                ),
            },
            "filename": f"{requested_report_type.lower()}_{entry.exam_date.isoformat()}.pdf",
            "metadata": [
                [
                    sheet.cell(row=row, column=column).value
                    for column in range(1, sheet.max_column + 1)
                ]
                for row in range(1, 10)
                if any(
                    sheet.cell(row=row, column=column).value is not None
                    for column in range(1, sheet.max_column + 1)
                )
            ],
            "columns": [
                sheet.cell(row=10, column=column).value
                for column in range(1, column_count + 1)
            ],
            "column_groups": column_groups,
            "rows": [
                [
                    sheet.cell(row=row, column=column).value
                    for column in range(1, column_count + 1)
                ]
                for row in range(11, sheet.max_row + 1)
            ],
        }
        draft, draft_table_missing = _load_report_draft(
            entry,
            requested_report_type,
        )
        if draft:
            stale_faculty_duty_draft = (
                requested_report_type == "FACULTY_DUTY"
                and draft.content.get("columns") == LEGACY_FACULTY_DUTY_COLUMNS
            )
            if stale_faculty_duty_draft:
                response_data["draft_storage_warning"] = (
                    "An older Faculty Duty Report draft was skipped because it "
                    "contained the previous faculty-duty layout. Fresh duty "
                    "assignments are shown; save again to create an updated draft."
                )
            else:
                for field in (
                    "title",
                    "metadata",
                    "columns",
                    "rows",
                    "table_width",
                    "template_data",
                ):
                    if field in draft.content:
                        response_data[field] = draft.content[field]
                response_data["saved_document"] = draft.content.get("document")
        if draft_table_missing:
            response_data["draft_storage_warning"] = REPORT_DRAFT_MIGRATION_MESSAGE
        return Response(response_data)

    @staticmethod
    def _add_report_metadata(sheet, report_type, entry):
        examination = (
            f"{entry.exam_session.session_name} "
            f"{entry.exam_session.academic_year}"
        )
        exam_date = entry.exam_date.strftime("%d-%m-%Y")
        exam_time = (
            f"{entry.start_time.strftime('%H:%M')} to "
            f"{entry.end_time.strftime('%H:%M')}"
        )
        session = GenerateExamReportAPIView._session_name(entry)
        course = GenerateExamReportAPIView._course_label(entry)
        subject = entry.subject.subject_name
        subject_code = entry.subject.subject_code

        if report_type == "STUDENT_ATTENDANCE":
            rows = [
                ["FORMAT No. 5"],
                ["Format for examinees attendance report"],
                ["ATTENDANCE REPORT"],
                ["Examination", examination],
                ["Name Of The Exam Center", EXAM_CENTER_NAME],
                [
                    "Exam Center No.", EXAM_CENTER_CODE,
                    "Date", exam_date, "Time", exam_time,
                ],
                ["Course + Sem. + Master", course],
                ["Examination Block No.", "", "Name of the Supervisor", ""],
                [
                    "Name of Subject", subject,
                    "Subject Code No.", subject_code,
                ],
            ]
        elif report_type == "PRESENT_ABSENT":
            rows = [
                ["MAHARASHTRA STATE BOARD OF TECHNICAL EDUCATION, MUMBAI."],
                ["ATTENDANCE REPORT-“B”"],
                ["Examination", examination],
                ["Name Of Institute & Code No. Of Institute", EXAM_CENTER_NAME, EXAM_CENTER_CODE],
                [],
                ["Date", exam_date, "Session", session],
                ["Signature of Examination Supervisor", "", "Signature of Principal / Officer-in-Charge", ""],
                ["(Examination Centre)"],
                [],
            ]
        elif report_type in {"BLOCK_WISE", "GATE_CHART"}:
            title = REPORT_TITLES[report_type]
            rows = [
                ["MAHARASHTRA STATE BOARD OF TECHNICAL EDUCATION, MUMBAI"],
                [title],
                ["Examination", examination],
                ["Date", exam_date, "Day", "", "Session", session],
                ["Exam Center", EXAM_CENTER_NAME, "Inst. Code / Exam Center Code", EXAM_CENTER_CODE],
                [],
                [],
                [],
                [],
            ]
        elif report_type == "RELIEVING_REPORT":
            rows = [
                ["RELIEVING REPORT"],
                ["Examination", examination],
                ["Name of Reliever", ""],
                ["DATE", exam_date, "SESSION", session],
                ["Reliever Sign", "", "Officer in-Charge", ""],
                [],
                [],
                [],
                [],
            ]
        elif report_type == "BENCH_ARRANGEMENT":
            rows = [
                ["MAHARASHTRA STATE BOARD OF TECHNICAL EDUCATION, MUMBAI"],
                ["BENCH ARRANGEMENT"],
                ["Examination", examination, "Block No.", "", "Block / Room No.", ""],
                ["Date", exam_date, "Day", "", "Session", session],
                ["Exam Center", EXAM_CENTER_NAME, "Exam Center", EXAM_CENTER_CODE],
                ["Courses & Subjects", f"{course} - {subject} ({subject_code}) - [{exam_time}]"],
                [],
                [],
                ["Sign. of Officer-Incharge", ""],
            ]
        elif report_type == "SUPERVISOR_REPORT":
            rows = [
                ["SUPERVISOR REPORT"],
                ["Name of Supervisor", "", "Exam", examination, "Block No.", ""],
                ["Course", course, "Exam Day", "", "Date", exam_date, "Time", exam_time],
                ["Name of Institute", EXAM_CENTER_NAME, "Session", session],
                ["Inst Code", EXAM_CENTER_CODE, "Exam Center Code", EXAM_CENTER_CODE, "Block Location / Room No.", ""],
                ["Seat Numbers From"],
                [],
                ["Subject", subject, "Subject Code", subject_code],
                [],
            ]
        else:
            rows = [
                ["MAHARASHTRA STATE BOARD OF TECHNICAL EDUCATION, MUMBAI"],
                [REPORT_TITLES[report_type]],
                ["Generated", timezone.localtime().strftime("%d %b %Y %H:%M")],
                ["Examination", examination],
                [
                    "Name of Exam Centre", EXAM_CENTER_NAME,
                    "Exam Center No.", EXAM_CENTER_CODE,
                    "Institute Code", EXAM_CENTER_CODE,
                ],
                ["Date", exam_date, "Session", session],
                ["Course / Semester", course, "Subject", subject, "Subject Code", subject_code],
                [
                    "Exam Time",
                    exam_time,
                    "Student Reporting Time",
                    calculate_student_reporting_time(
                        entry.start_time
                    ).strftime("%H:%M"),
                    "Faculty Reporting Time",
                    (
                        entry.faculty_reporting_time.strftime("%H:%M")
                        if entry.faculty_reporting_time
                        else ""
                    ),
                    "Exam Mode",
                    entry.exam_mode,
                ],
                [],
            ]

        for row in rows:
            sheet.append(row)

    def _add_template_data_rows(self, sheet, template, entry):
        columns = template["columns"]
        allocations = list(self._student_allocations([entry]))
        include_students = any(
            "seat" in column.casefold()
            or "candidate" in column.casefold()
            for column in columns
        )
        source_rows = allocations if include_students else [None]
        for serial_number, allocation in enumerate(source_rows, start=1):
            row = []
            for column in columns:
                label = column.casefold()
                if "sr." in label and "no" in label:
                    value = serial_number
                elif re.search(r"\bdate\b", label) or "day of exam" in label:
                    value = entry.exam_date.strftime("%d-%m-%Y")
                elif "session" in label:
                    value = self._session_name(entry)
                elif "subject code" in label:
                    value = entry.subject.subject_code
                elif "subject title" in label or label == "subject":
                    value = entry.subject.subject_name
                elif (
                    "course" in label
                    or "year" in label
                    or "semester" in label
                ):
                    value = self._course_label(entry)
                elif "exam center code" in label or "institute code" in label:
                    value = EXAM_CENTER_CODE
                elif "exam center" in label or "institute" in label:
                    value = EXAM_CENTER_NAME
                elif "seat" in label and allocation:
                    value = (
                        allocation.official_seat_number
                        or allocation.student.seat_number
                    )
                else:
                    value = ""
                row.append(value)
            sheet.append(row)
        if not source_rows:
            for _ in range(8):
                sheet.append([""] * len(columns))

    @staticmethod
    def _is_coordinator(user):
        return (
            user.is_staff
            or user.is_superuser
            or UserProfile.objects.filter(
                user=user,
                is_active=True,
                role__in=[
                    UserProfile.Role.ADMIN,
                    UserProfile.Role.EXAM_COORDINATOR,
                ],
            ).exists()
        )

    @staticmethod
    def _session_name(timetable_entry):
        return (
            "Morning"
            if timetable_entry.start_time.hour < 13
            else "Afternoon"
        )

    @staticmethod
    def _course_label(timetable_entry):
        latest_run = AllocationRun.objects.filter(
            timetable_entry=timetable_entry,
            status="COMPLETED",
        ).order_by("-created_at", "-pk").first()
        if latest_run:
            course_codes = list(
                StudentSeatAllocation.objects.filter(
                    allocation_run=latest_run,
                )
                .exclude(student__course_code="")
                .values_list("student__course_code", flat=True)
                .distinct()
            )
            valid_course_codes = {
                course_code.strip()
                for course_code in course_codes
                if course_code.strip() not in {
                    timetable_entry.exam_session.academic_year.strip(),
                    timetable_entry.subject.semester.academic_year.strip(),
                }
            }
            if len(valid_course_codes) == 1:
                return valid_course_codes.pop()
        return f"Semester {timetable_entry.subject.semester.semester_number}"

    @staticmethod
    def _seat_range(seats):
        if not seats:
            return ""
        if len(seats) == 1:
            return seats[0]
        try:
            numbers = [int(seat) for seat in seats]
        except ValueError:
            return ", ".join(seats)
        if numbers == list(range(numbers[0], numbers[-1] + 1)):
            return f"{numbers[0]} TO {numbers[-1]}"
        return ", ".join(seats)

    def _add_faculty_duty_report(self, sheet, entries):
        sheet.append(
            [
                "Exam date",
                "Session",
                "Subject code",
                "Subject",
                "Room / duty area",
                "Faculty ID",
                "Faculty",
                "Department",
                "Duty type",
                "Duty status",
            ]
        )

        assignments = (
            DutyAssignment.objects.filter(
                timetable_entry__in=entries,
                status__in=["ASSIGNED", "REPORTED"],
            )
            .select_related(
                "timetable_entry__subject",
                "faculty__department",
                "room",
                "room__floor__block",
            )
            .order_by(
                "timetable_entry__exam_date",
                "timetable_entry__start_time",
                "faculty__employee_id",
            )
        )

        for duty in assignments:
            entry = duty.timetable_entry
            subject = entry.subject

            sheet.append(
                [
                    entry.exam_date.strftime("%d-%m-%Y"),
                    self._session_name(entry),
                    subject.subject_code,
                    subject.subject_name,
                    (
                        duty.room.room_number
                        if duty.room_id
                        else "All allocated rooms (roving)"
                        if duty.duty_type == "RELIEVER"
                        else "Not assigned"
                    ),
                    duty.faculty.employee_id,
                    " ".join(
                        value
                        for value in (
                            duty.faculty.first_name,
                            duty.faculty.last_name,
                        )
                        if value
                    ),
                    (
                        duty.faculty.department.department_name
                        if duty.faculty.department_id
                        else ""
                    ),
                    duty.get_duty_type_display(),
                    duty.get_status_display(),
                ]
            )

    def _add_department_report(self, sheet, entries):
        sheet.append(
            [
                "Employee ID",
                "Faculty",
                "Department",
                "Total duties",
                "Supervisor duties",
                "Reliever duties",
            ]
        )

        faculty_ids = (
            DutyAssignment.objects.filter(timetable_entry__in=entries)
            .values_list("faculty_id", flat=True)
            .distinct()
        )

        faculty_members = (
            Faculty.objects.filter(id__in=faculty_ids)
            .select_related("department")
            .order_by("department__department_name", "employee_id")
        )

        for faculty in faculty_members:
            duties = DutyAssignment.objects.filter(
                faculty=faculty,
                timetable_entry__in=entries,
            )

            total = duties.count()
            supervisor_count = duties.filter(
                duty_type="SUPERVISOR"
            ).count()
            reliever_count = duties.filter(
                duty_type="RELIEVER"
            ).count()

            sheet.append(
                [
                    faculty.employee_id,
                    str(faculty),
                    (
                        faculty.department.department_name
                        if faculty.department_id
                        else ""
                    ),
                    total,
                    supervisor_count,
                    reliever_count,
                ]
            )

    def _add_classroom_report(self, sheet, entries):
        sheet.append(
            [
                "Exam date",
                "Subject code",
                "Subject",
                "Room",
                "Block",
                "Floor",
                "Allocated students",
                "Room capacity",
                "Occupancy %",
            ]
        )

        room_allocations = {}
        for allocation in self._student_allocations(entries):
            entry = allocation.allocation_run.timetable_entry
            key = (entry.pk, allocation.room_id)
            room_allocations.setdefault(key, [entry, allocation.room, 0])
            room_allocations[key][2] += 1

        for entry, room, student_count in room_allocations.values():
            capacity = room.capacity or 0
            occupancy = (
                round(student_count * 100 / capacity, 1)
                if capacity
                else ""
            )

            sheet.append(
                [
                    entry.exam_date.isoformat(),
                    entry.subject.subject_code,
                    entry.subject.subject_name,
                    room.room_number,
                    room.floor.block.block_name,
                    room.floor.floor_number,
                    student_count,
                    capacity,
                    occupancy,
                ]
            )

    @staticmethod
    def _student_allocations(entries):
        runs = (
            AllocationRun.objects.filter(
                timetable_entry__in=entries,
                status="COMPLETED",
            )
            .order_by("timetable_entry_id", "-created_at", "-pk")
            .values_list("timetable_entry_id", "pk")
        )
        latest_run_by_entry = {}
        for entry_id, run_id in runs:
            latest_run_by_entry.setdefault(entry_id, run_id)

        if not latest_run_by_entry:
            return StudentSeatAllocation.objects.none()

        return (
            StudentSeatAllocation.objects.filter(
                allocation_run_id__in=latest_run_by_entry.values(),
            )
            .select_related(
                "allocation_run__timetable_entry__subject",
                "allocation_run__timetable_entry__exam_session",
                "allocation_run",
                "student__department",
                "student__semester",
                "room__floor__block",
            )
            .order_by(
                "allocation_run__timetable_entry__exam_date",
                "room__floor__block__block_name",
                "room__room_number",
                "created_at",
                "pk",
            )
        )

    def _add_student_attendance_report(self, sheet, entries):
        sheet.append(
            [
                "Sr. No.",
                "Examination Seat No.",
                "Sr. Number of Answer Book",
                "Sr. Number/s of Supplements issued",
                "Signature of the examinee",
            ]
        )

        allocations = list(self._student_allocations(entries))
        for serial_number, allocation in enumerate(allocations, start=1):
            sheet.append(
                [
                    serial_number,
                    allocation.official_seat_number,
                    "",
                    "",
                    "",
                ]
            )
        for serial_number in range(len(allocations) + 1, 31):
            sheet.append([serial_number, "", "", "", ""])

    def _add_present_absent_report(self, sheet, entries):
        sheet.append(
            [
                "Sr. No.",
                "Course Year Master",
                "Subject Abbreviation",
                "TR / OR / PR / TW / SW / TH",
                "Date of Exam",
                "Total No. as per Marksheet",
                "Seat Nos. Allotted to Candidates",
                "Total Additional Candidates",
                "Seat Nos. of Absent Candidates",
                "Total Nos. of Candidates Absent",
                "Total Candidates Present",
            ]
        )
        allocations = list(self._student_allocations(entries))
        entry = entries[0]
        sheet.append(
            [
                1,
                self._course_label(entry),
                "",
                "",
                entry.exam_date.strftime("%d-%m-%Y"),
                "",
                ", ".join(
                    str(allocation.official_seat_number)
                    for allocation in allocations
                ),
                "",
                "",
                "",
                "",
            ]
        )

    def _add_gate_chart(self, sheet, entries):
            sheet.append(
                [
                    "Block No",
                    "Block Location",
                    "Institute Code",
                    "Course",
                    "Subject",
                    "Subject Code",
                    "Time",
                    "Exam Seat Numbers",
                    "Total",
                    "Grand Total",
                ]
            )
            grouped = {}
            for allocation in self._student_allocations(entries):
                entry = allocation.allocation_run.timetable_entry
                key = (entry.pk, allocation.room_id)
                grouped.setdefault(key, {
                    "entry": entry,
                    "room": allocation.room,
                    "seats": [],
                })["seats"].append(str(allocation.official_seat_number))

            for group in grouped.values():
                entry = group["entry"]
                seats = group["seats"]
                sheet.append(
                    [
                        group["room"].floor.block.block_name,
                        group["room"].room_number,
                        EXAM_CENTER_CODE,
                        str(entry.subject.semester),
                        entry.subject.subject_name,
                        entry.subject.subject_code,
                        (
                            f"{entry.start_time.strftime('%H:%M')} to "
                            f"{entry.end_time.strftime('%H:%M')}"
                        ),
                        self._seat_range(seats),
                        len(seats),
                        len(seats),
                    ]
                )

    def _add_bench_arrangement_report(self, sheet, entries):
        sheet.append(
            [
                "Exam date",
                "Session",
                "Subject code",
                "Subject",
                "Block",
                "Room",
                "Seat layout",
                "Bench / room seat",
                "Official exam seat no.",
                "Student name",
                "Course / semester",
            ]
        )

        for allocation in self._student_allocations(entries):
            entry = allocation.allocation_run.timetable_entry
            sheet.append(
                [
                    entry.exam_date.isoformat(),
                    self._session_name(entry),
                    entry.subject.subject_code,
                    entry.subject.subject_name,
                    allocation.room.floor.block.block_name,
                    allocation.room.room_number,
                    allocation.allocation_run.get_seat_layout_display(),
                    allocation.seat_number,
                    allocation.official_seat_number,
                    str(allocation.student),
                    str(allocation.student.semester),
                ]
            )

    def _add_supervisor_report(self, sheet, entries):
        sheet.append(
            [
                "Exam date",
                "Session",
                "Subject code",
                "Subject",
                "Block",
                "Room",
                "Supervisor / faculty",
                "Duty type",
                "Duty status",
                "Official seat numbers in room",
                "Supervisor signature",
                "Remarks",
            ]
        )

        assignments = (
            DutyAssignment.objects.filter(timetable_entry__in=entries)
            .select_related(
                "timetable_entry__subject",
                "faculty",
                "room__floor__block",
            )
            .order_by(
                "timetable_entry__exam_date",
                "room__floor__block__block_name",
                "room__room_number",
                "faculty__employee_id",
            )
        )

        seats_by_entry_and_room = {}
        for allocation in self._student_allocations(entries):
            key = (
                allocation.allocation_run.timetable_entry_id,
                allocation.room_id,
            )
            seats_by_entry_and_room.setdefault(key, []).append(
                str(allocation.official_seat_number)
            )

        for duty in assignments:
            entry = duty.timetable_entry
            room_seat_numbers = seats_by_entry_and_room.get(
                (entry.pk, duty.room_id),
                [],
            )
            sheet.append(
                [
                    entry.exam_date.isoformat(),
                    self._session_name(entry),
                    entry.subject.subject_code,
                    entry.subject.subject_name,
                    (
                        duty.room.floor.block.block_name
                        if duty.room_id
                        else ""
                    ),
                    duty.room.room_number if duty.room_id else "",
                    str(duty.faculty),
                    duty.duty_type,
                    duty.status,
                    ", ".join(room_seat_numbers),
                    "",
                    "",
                ]
            )

    def _add_block_report(self, sheet, entries):
        sheet.append(
            [
                "Block No",
                "Block Location",
                "Supervisor Name",
                "Supervisor Sign",
                "Reliever Name",
                "Reliever Sign",
                "Institute Code",
                "Course",
                "Subject",
                "Subject Code",
                "Time",
                "Exam Seat Numbers",
                "Total",
                "Grand Total",
            ]
        )

        assignments = (
            DutyAssignment.objects.filter(timetable_entry__in=entries)
            .select_related(
                "timetable_entry__subject",
                "faculty__department",
                "room__floor__block",
            )
            .order_by(
                "room__floor__block__block_name",
                "room__room_number",
            )
        )

        grouped_duties = {}
        for duty in assignments:
            key = (duty.timetable_entry_id, duty.room_id)
            group = grouped_duties.setdefault(key, {
                "entry": duty.timetable_entry,
                "room": duty.room,
                "supervisor": "",
                "reliever": "",
            })
            if duty.duty_type == "SUPERVISOR":
                group["supervisor"] = str(duty.faculty)
            elif duty.duty_type == "RELIEVER":
                group["reliever"] = str(duty.faculty)

        seats_by_entry_room = {}
        for allocation in self._student_allocations(entries):
            key = (
                allocation.allocation_run.timetable_entry_id,
                allocation.room_id,
            )
            seats_by_entry_room.setdefault(key, []).append(
                str(allocation.official_seat_number)
            )

        for key, group in grouped_duties.items():
            entry = group["entry"]
            room = group["room"]
            seats = seats_by_entry_room.get(key, [])
            sheet.append(
                [
                    room.floor.block.block_name if room else "",
                    room.room_number if room else "",
                    group["supervisor"],
                    "",
                    group["reliever"],
                    "",
                    "",
                    str(entry.subject.semester),
                    entry.subject.subject_name,
                    entry.subject.subject_code,
                    (
                        f"{entry.start_time.strftime('%H:%M')} to "
                        f"{entry.end_time.strftime('%H:%M')}"
                    ),
                    (
                        self._seat_range(seats)
                        if seats
                        else ""
                    ),
                    len(seats),
                    len(seats),
                ]
            )

    def _add_relieving_report(self, sheet, entries):
        sheet.append(
            [
                "Block No.",
                "Name of Supervisor",
                "Time Out",
                "Time In",
                "Sign Of Supervisor",
            ]
        )
        assignments = (
            DutyAssignment.objects.filter(
                timetable_entry__in=entries,
                duty_type="RELIEVER",
            )
            .select_related("faculty", "room__floor__block")
            .order_by(
                "room__floor__block__block_name",
                "room__room_number",
                "faculty__employee_id",
            )
        )
        for reliever_duty in assignments:
            supervisor = DutyAssignment.objects.filter(
                timetable_entry=reliever_duty.timetable_entry,
                room=reliever_duty.room,
                duty_type="SUPERVISOR",
            ).select_related("faculty").first()
            sheet.append(
                [
                    (
                        reliever_duty.room.floor.block.block_name
                        if reliever_duty.room_id
                        else ""
                    ),
                    str(supervisor.faculty) if supervisor else "",
                    "",
                    "",
                    "",
                ]
            )

    @staticmethod
    def _add_complete_exam_report(sheet, entries):
        sheet.append(
            [
                "Exam date",
                "Session",
                "Start",
                "End",
                "Exam session",
                "Academic year",
                "Subject code",
                "Subject",
                "Department",
                "Rooms allocated",
                "Students allocated",
                "Duties assigned",
                "Reported duties",
            ]
        )

        for entry in entries:
            latest_run = AllocationRun.objects.filter(
                timetable_entry=entry,
                status="COMPLETED",
            ).order_by("-created_at", "-pk").first()
            seat_allocations = list(
                StudentSeatAllocation.objects.filter(
                    allocation_run=latest_run,
                )
                .select_related("room")
                .order_by("room__room_number", "created_at", "pk")
            )
            room_counts = {}
            for allocation in seat_allocations:
                room_counts[allocation.room_id] = (
                    room_counts.get(allocation.room_id, 0) + 1
                )
            rooms = {
                allocation.room_id: allocation.room
                for allocation in seat_allocations
            }
            duties = list(
                DutyAssignment.objects.filter(timetable_entry=entry)
            )

            sheet.append(
                [
                    entry.exam_date.isoformat(),
                    (
                        "Morning"
                        if entry.start_time.hour < 13
                        else "Afternoon"
                    ),
                    entry.start_time.strftime("%H:%M"),
                    entry.end_time.strftime("%H:%M"),
                    entry.exam_session.session_name,
                    entry.exam_session.academic_year,
                    entry.subject.subject_code,
                    entry.subject.subject_name,
                    (
                        entry.subject.department.department_name
                        if entry.subject.department_id
                        else ""
                    ),
                    ", ".join(
                        rooms[room_id].room_number
                        for room_id in room_counts
                    ),
                    len(seat_allocations),
                    len(duties),
                    sum(
                        1
                        for duty in duties
                        if duty.status == "REPORTED"
                    ),
                ]
            )


class ReportDraftAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def _is_coordinator(user):
        return GenerateExamReportAPIView._is_coordinator(user)

    def _get_identity(self, request):
        timetable_entry_id = request.query_params.get(
            "timetable_entry_id"
        ) or request.data.get("timetable_entry_id")
        report_type = str(
            request.query_params.get("report_type")
            or request.data.get("report_type")
            or ""
        ).upper()
        if not timetable_entry_id:
            return None, None, Response(
                {"detail": "Select a timetable entry."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if report_type not in GenerateExamReportAPIView.REPORT_TYPES:
            return None, None, Response(
                {"detail": "Choose a supported report type."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            entry = ExamTimetableEntry.objects.get(pk=timetable_entry_id)
        except (ExamTimetableEntry.DoesNotExist, ValueError, TypeError):
            return None, None, Response(
                {"detail": "The selected timetable entry was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return entry, report_type, None

    def get(self, request):
        if not self._is_coordinator(request.user):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        entry, report_type, error = self._get_identity(request)
        if error:
            return error
        draft, table_missing = _load_report_draft(entry, report_type)
        if table_missing:
            return Response(
                {"detail": REPORT_DRAFT_MIGRATION_MESSAGE},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            "content": draft.content if draft else {},
            "updated_at": draft.updated_at if draft else None,
        })

    def put(self, request):
        if not self._is_coordinator(request.user):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )
        entry, report_type, error = self._get_identity(request)
        if error:
            return error
        content = request.data.get("content")
        if not isinstance(content, dict):
            return Response(
                {"detail": "Report draft content must be an object."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        allowed_fields = {
            "title",
            "metadata",
            "columns",
            "rows",
            "table_width",
            "template_data",
            "document",
        }
        if set(content) - allowed_fields:
            return Response(
                {"detail": "Report draft contains unsupported fields."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if "table_width" in content and (
            not isinstance(content["table_width"], (int, float))
            or isinstance(content["table_width"], bool)
            or not 50 <= content["table_width"] <= 100
        ):
            return Response(
                {"detail": "Report table width must be between 50 and 100."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            serialized_content = json.dumps(content, ensure_ascii=False)
        except (TypeError, ValueError):
            return Response(
                {"detail": "Report draft must contain valid JSON data."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(serialized_content.encode("utf-8")) > 2_000_000:
            return Response(
                {"detail": "Report draft exceeds the 2 MB size limit."},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        try:
            draft, _created = ReportDraft.objects.update_or_create(
                timetable_entry=entry,
                report_type=report_type,
                defaults={
                    "content": content,
                    "updated_by": request.user,
                },
            )
        except (OperationalError, ProgrammingError) as error:
            if not _is_missing_report_draft_table(error):
                raise
            logger.error(
                "%s Database error: %s",
                REPORT_DRAFT_MIGRATION_MESSAGE,
                error,
            )
            return Response(
                {"detail": REPORT_DRAFT_MIGRATION_MESSAGE},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({
            "content": draft.content,
            "updated_at": draft.updated_at,
        })
