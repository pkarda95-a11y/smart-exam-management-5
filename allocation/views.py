from io import BytesIO

from django.http import HttpResponse

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from rest_framework import status, viewsets
from rest_framework.decorators import action, api_view, permission_classes
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from django.db import transaction
from django.db.models import Q

from .models import AllocationRun, StudentSeatAllocation
from .serializers import (
    AllocationRunSerializer,
    StudentSeatAllocationSerializer,
)
from .services import AllocationService
from .ml_duty_allocator import DutyAllocator
from accounts.models import UserProfile
from accounts.models import StudentRegistrationOTP
from accounts.permissions import (
    IsExamManagementRole,
    IsExamOperator,
    IsSeatAllocationViewer,
)
from duty_management.models import DutyAssignment
from students.models import Student

from examinations.models import ExamTimetableEntry
from ml.run_allocation import run_student_allocation


ACTIVE_DUTY_STATUSES = (
    "ASSIGNED",
    "REPORTED",
    "REPLACEMENT_PENDING",
)


def has_protected_duties_for_sitting(timetable_entry):
    return DutyAssignment.objects.filter(
        timetable_entry__exam_session_id=timetable_entry.exam_session_id,
        timetable_entry__exam_date=timetable_entry.exam_date,
        timetable_entry__start_time=timetable_entry.start_time,
        timetable_entry__end_time=timetable_entry.end_time,
        status__in=ACTIVE_DUTY_STATUSES,
    ).exists()


# ============================================================
# ALLOCATION RUN VIEWSET
# ============================================================

class AllocationRunViewSet(viewsets.ModelViewSet):
    queryset = (
        AllocationRun.objects
        .select_related(
            "timetable_entry",
            "timetable_entry__subject",
        )
        .all()
        .order_by("-created_at", "-pk")
    )

    serializer_class = AllocationRunSerializer
    permission_classes = [IsExamManagementRole]

    def get_queryset(self):
        queryset = super().get_queryset()

        timetable_entry = self.request.query_params.get(
            "timetable_entry"
        )
        allocation_status = self.request.query_params.get("status")
        algorithm = self.request.query_params.get("algorithm")

        if timetable_entry:
            queryset = queryset.filter(
                timetable_entry_id=timetable_entry
            )

        if allocation_status:
            queryset = queryset.filter(status=allocation_status)

        if algorithm:
            queryset = queryset.filter(algorithm=algorithm)

        return queryset

    @action(
        detail=True,
        methods=["get"],
        url_path="export",
    )
    def export(self, request, pk=None):
        if not (
            request.user.is_staff
            or request.user.is_superuser
            or UserProfile.objects.filter(
                user=request.user,
                is_active=True,
                role__in=[
                    UserProfile.Role.ADMIN,
                    UserProfile.Role.EXAM_COORDINATOR,
                ],
            ).exists()
        ):
            return Response(
                {"detail": "Only Admin or Exam Coordinator can export allocations."},
                status=status.HTTP_403_FORBIDDEN,
            )

        run = self.get_object()
        if run.status != "COMPLETED":
            return Response(
                {"detail": "Only completed allocation runs can be exported."},
                status=status.HTTP_409_CONFLICT,
            )

        entry = run.timetable_entry
        allocations = list(
            StudentSeatAllocation.objects.filter(allocation_run=run)
            .select_related(
                "student__department",
                "student__semester",
                "room__floor__block__campus",
            )
            .order_by(
                "room__floor__block__campus__campus_name",
                "room__floor__block__block_name",
                "room__floor__floor_number",
                "room__room_number",
                "created_at",
                "pk",
            )
        )
        if not allocations:
            return Response(
                {"detail": "This completed run has no saved student seats."},
                status=status.HTTP_404_NOT_FOUND,
            )

        workbook = Workbook()
        seats_sheet = workbook.active
        seats_sheet.title = "Student Seats"
        seats_sheet.append(["SMART EXAM MANAGEMENT — STUDENT ALLOCATION"])
        seats_sheet.append(["Allocation run", run.name])
        seats_sheet.append(["Subject", entry.subject.subject_name])
        seats_sheet.append([
            "Exam date / time",
            (
                f"{entry.exam_date:%d-%b-%Y} · "
                f"{entry.start_time:%H:%M}-{entry.end_time:%H:%M}"
            ),
        ])
        seats_sheet.append(["Exam mode", entry.exam_mode])
        seats_sheet.append(["Seat layout", run.get_seat_layout_display()])
        seats_sheet.append(["Students allocated", len(allocations)])
        seats_sheet.append([])
        seats_sheet.append([
            "Bench / Exam Seat",
            "MSBTE Seat Number",
            "Enrollment Number",
            "Student Name",
            "Department",
            "Semester",
            "Campus",
            "Block",
            "Floor",
            "Room",
            "Location Code",
            "Room Type",
            "Usable Seats",
            "Available PCs",
        ])

        room_totals = {}
        for allocation in allocations:
            student = allocation.student
            room = allocation.room
            usable_seats = (
                min(int(room.capacity or 0), int(room.computer_count or 0))
                if room.location_type == "LAB"
                else int(room.capacity or 0)
            )
            seats_sheet.append([
                allocation.seat_number,
                allocation.official_seat_number,
                student.enrollment_number,
                str(student).strip(),
                student.department.department_name,
                str(student.semester),
                room.floor.block.campus.campus_name,
                room.floor.block.block_name,
                room.floor.floor_number,
                room.room_name or room.room_number,
                room.location_code or "",
                room.location_type,
                usable_seats,
                room.computer_count if room.location_type == "LAB" else "",
            ])
            room_totals.setdefault(room.pk, {
                "room": room,
                "students": 0,
            })["students"] += 1

        faculty_sheet = workbook.create_sheet("Faculty Duties")
        faculty_sheet.append(["SMART EXAM MANAGEMENT — FACULTY DUTY ALLOCATION"])
        faculty_sheet.append(["Allocation run", run.name])
        faculty_sheet.append(["Subject", entry.subject.subject_name])
        faculty_sheet.append([
            "Exam date / time",
            (
                f"{entry.exam_date:%d-%b-%Y} · "
                f"{entry.start_time:%H:%M}-{entry.end_time:%H:%M}"
            ),
        ])
        faculty_sheet.append(["Faculty reporting time", entry.faculty_reporting_time or ""])

        duty_assignments = list(
            DutyAssignment.objects.filter(
                timetable_entry=entry,
            )
            .exclude(status__in=("CANCELLED", "REPLACED"))
            .select_related(
                "faculty",
                "faculty__department",
                "room",
                "room__floor",
                "room__floor__block",
                "room__floor__block__campus",
            )
            .order_by("duty_type", "room__room_number", "faculty__employee_id", "pk")
        )
        faculty_sheet.append(["Faculty duties allocated", len(duty_assignments)])
        faculty_sheet.append([])
        faculty_sheet.append([
            "Duty Type",
            "Status",
            "Employee ID",
            "Faculty Name",
            "Department",
            "Reporting Time",
            "Campus",
            "Block",
            "Floor",
            "Duty Area / Room",
            "Location Code",
        ])

        for assignment in duty_assignments:
            faculty = assignment.faculty
            room = assignment.room
            faculty_sheet.append([
                assignment.get_duty_type_display(),
                assignment.get_status_display(),
                faculty.employee_id,
                f"{faculty.first_name} {faculty.last_name or ''}".strip(),
                faculty.department.department_name if faculty.department else "",
                (
                    entry.faculty_reporting_time.strftime("%H:%M")
                    if entry.faculty_reporting_time else ""
                ),
                room.floor.block.campus.campus_name if room else "",
                room.floor.block.block_name if room else "",
                room.floor.floor_number if room else "",
                (
                    room.room_name or room.room_number
                    if room
                    else (
                        "Roaming - all allocated rooms"
                        if assignment.duty_type == "RELIEVER"
                        else "Not assigned"
                    )
                ),
                room.location_code if room else "",
            ])

        locations_sheet = workbook.create_sheet("Location Summary")
        locations_sheet.append(["LOCATION SUMMARY"])
        locations_sheet.append([
            "Campus",
            "Block",
            "Floor",
            "Room",
            "Location Code",
            "Room Type",
            "Available PCs",
            "Usable Seats",
            "Students Allocated",
        ])
        for details in room_totals.values():
            room = details["room"]
            usable_seats = (
                min(int(room.capacity or 0), int(room.computer_count or 0))
                if room.location_type == "LAB"
                else int(room.capacity or 0)
            )
            locations_sheet.append([
                room.floor.block.campus.campus_name,
                room.floor.block.block_name,
                room.floor.floor_number,
                room.room_name or room.room_number,
                room.location_code or "",
                room.location_type,
                room.computer_count if room.location_type == "LAB" else "",
                usable_seats,
                details["students"],
            ])

        for sheet, header_row, title_row in (
            (seats_sheet, 9, 1),
            (faculty_sheet, 8, 1),
            (locations_sheet, 2, 1),
        ):
            sheet.freeze_panes = f"A{header_row + 1}"
            sheet.sheet_view.showGridLines = False
            sheet.auto_filter.ref = (
                f"A{header_row}:{get_column_letter(sheet.max_column)}"
                f"{sheet.max_row}"
            )
            sheet.merge_cells(
                start_row=title_row,
                start_column=1,
                end_row=title_row,
                end_column=sheet.max_column,
            )
            sheet.cell(title_row, 1).font = Font(
                bold=True,
                size=15,
                color="700B29",
            )
            for cell in sheet[header_row]:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(
                    fill_type="solid",
                    fgColor="B4232F",
                )
                cell.alignment = Alignment(
                    wrap_text=True,
                    vertical="center",
                )
            for column_index in range(1, sheet.max_column + 1):
                longest = max(
                    len(str(sheet.cell(row, column_index).value or ""))
                    for row in range(1, sheet.max_row + 1)
                )
                sheet.column_dimensions[
                    get_column_letter(column_index)
                ].width = min(max(longest + 2, 12), 36)

        output = BytesIO()
        workbook.save(output)
        subject_code = "".join(
            char if char.isalnum() or char in "-_" else "_"
            for char in entry.subject.subject_code
        )
        response = HttpResponse(
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            f'attachment; filename="allocation_{subject_code}_run_{run.pk}.xlsx"'
        )
        return response

    # --------------------------------------------------------
    # EXISTING ALLOCATION SERVICE
    # POST /api/allocation/runs/generate/
    # --------------------------------------------------------

    @action(
        detail=False,
        methods=["post"],
        url_path="generate",
    )
    def generate(self, request):
        timetable_entry_id = request.data.get("timetable_entry")
        name = str(request.data.get("name") or "").strip()
        algorithm = request.data.get("algorithm", "RULE_BASED")
        seat_layout = request.data.get("seat_layout", "STRAIGHT")

        if not timetable_entry_id:
            return Response(
                {"error": "timetable_entry is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not name:
            return Response(
                {"error": "name is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            with transaction.atomic():
                timetable_entry = (
                    ExamTimetableEntry.objects
                    .select_for_update()
                    .get(pk=timetable_entry_id)
                )
                if has_protected_duties_for_sitting(timetable_entry):
                    return Response(
                        {
                            "error": (
                                "Student allocation cannot be regenerated "
                                "because faculty duties for this simultaneous "
                                "sitting are reported or in a replacement "
                                "workflow. Resolve those duties first."
                            )
                        },
                        status=status.HTTP_409_CONFLICT,
                    )

                allocation_run = AllocationService.create_allocation_run(
                    timetable_entry_id=timetable_entry.pk,
                    name=name,
                    algorithm=algorithm,
                    seat_layout=seat_layout,
                )

            serializer = self.get_serializer(allocation_run)

            return Response(
                serializer.data,
                status=status.HTTP_201_CREATED,
            )

        except ExamTimetableEntry.DoesNotExist:
            return Response(
                {"error": "Timetable entry was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        except ValueError as error:
            return Response(
                {"error": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

    @action(
        detail=False,
        methods=["post"],
        url_path="generate-session",
    )
    def generate_session(self, request):
        seat_layout = request.data.get("seat_layout", "STRAIGHT")

        entries = list(
            ExamTimetableEntry.objects.filter(
                exam_session__is_active=True,
            )
            .select_related("subject", "exam_session")
            .order_by(
                "exam_date",
                "start_time",
                "id",
            )
        )
        if not entries:
            return Response(
                {"error": "No exams were found in an active timetable session."},
                status=status.HTTP_404_NOT_FOUND,
            )

        generated_runs = []
        skipped_runs = 0
        skipped_no_students = []
        stale_allocations = []
        try:
            with transaction.atomic():
                for entry in entries:
                    locked_entry = (
                        ExamTimetableEntry.objects
                        .select_for_update()
                        .select_related("subject", "exam_session")
                        .get(pk=entry.pk)
                    )
                    existing_run = (
                        AllocationRun.objects.filter(
                            timetable_entry=locked_entry,
                            status="COMPLETED",
                        )
                        .order_by("-created_at", "-pk")
                        .first()
                    )
                    if existing_run:
                        issues = AllocationService.get_completed_run_issues(
                            existing_run
                        )
                        if not issues:
                            skipped_runs += 1
                            continue

                    if has_protected_duties_for_sitting(locked_entry):
                        if existing_run:
                            stale_allocations.append({
                                "subject_code": locked_entry.subject.subject_code,
                                "exam_date": locked_entry.exam_date.isoformat(),
                                "status": "blocked",
                                "issues": issues,
                                "reason": (
                                    "Existing duties are reported or in a "
                                    "replacement workflow; resolve them "
                                    "before refreshing seats."
                                ),
                            })
                            continue
                        raise ValueError(
                            f"{locked_entry.subject.subject_code} on "
                            f"{locked_entry.exam_date:%Y-%m-%d} cannot be "
                            "allocated because faculty duties for this "
                            "simultaneous sitting are reported or in a "
                            "replacement workflow. Resolve those duties first."
                        )

                    if not AllocationService.get_students_for_exam(
                        locked_entry
                    ):
                        if existing_run:
                            AllocationRun.objects.filter(
                                timetable_entry=locked_entry,
                                status="COMPLETED",
                            ).update(status="SUPERSEDED")
                            stale_allocations.append({
                                "subject_code": locked_entry.subject.subject_code,
                                "exam_date": locked_entry.exam_date.isoformat(),
                                "status": "superseded",
                                "issues": issues,
                                "reason": (
                                    "No active eligible students remain; "
                                    "previous completed runs were retained "
                                    "in history but are no longer current."
                                ),
                            })
                        skipped_no_students.append(
                            {
                                "subject_code": (
                                    locked_entry.subject.subject_code
                                ),
                                "exam_date": (
                                    locked_entry.exam_date.isoformat()
                                ),
                                "reason": (
                                    "No active students match this exam's "
                                    "department, semester, and appearing "
                                    "subject."
                                ),
                            }
                        )
                        continue

                    if existing_run:
                        stale_allocations.append({
                            "subject_code": locked_entry.subject.subject_code,
                            "exam_date": locked_entry.exam_date.isoformat(),
                            "status": "refreshed",
                            "issues": issues,
                        })

                    try:
                        run = AllocationService.create_allocation_run(
                            timetable_entry_id=locked_entry.pk,
                            name=(
                                f"{locked_entry.subject.subject_code} - "
                                f"{locked_entry.exam_date:%Y-%m-%d}"
                            ),
                            algorithm="RULE_BASED",
                            seat_layout=seat_layout,
                        )
                    except ValueError as error:
                        raise ValueError(
                            f"{locked_entry.subject.subject_code} on "
                            f"{locked_entry.exam_date:%Y-%m-%d}: {error}"
                        ) from error
                    classroom_names = list(
                        run.seat_allocations
                        .select_related("room")
                        .order_by("room__room_number")
                        .values_list("room__room_name", "room__room_number")
                        .distinct()
                    )
                    classroom_label = ", ".join(
                        room_name or room_number
                        for room_name, room_number in classroom_names
                    )
                    run.name = (
                        f"{entry.subject.subject_code} - {classroom_label}"
                    )[:150]
                    run.save(update_fields=["name"])
                    generated_runs.append(run)
        except ValueError as error:
            return Response(
                {
                    "error": (
                        "Session allocation was not completed; no runs "
                        f"were saved. {error}"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "sessions": list({
                    entry.exam_session_id: {
                        "id": entry.exam_session_id,
                        "name": entry.exam_session.session_name,
                        "academic_year": entry.exam_session.academic_year,
                    }
                    for entry in entries
                }.values()),
                "total_exams": len(entries),
                "written_exams": sum(
                    entry.exam_mode != "ONLINE" for entry in entries
                ),
                "online_exams": sum(
                    entry.exam_mode == "ONLINE" for entry in entries
                ),
                "generated_runs": len(generated_runs),
                "skipped_runs": skipped_runs,
                "skipped_no_students": skipped_no_students,
                "stale_allocations": stale_allocations,
                "runs": self.get_serializer(generated_runs, many=True).data,
            },
            status=(
                status.HTTP_201_CREATED
                if generated_runs
                else status.HTTP_200_OK
            ),
        )

    @action(
        detail=False,
        methods=["post"],
        url_path="train-online-lab-model",
    )
    def train_online_lab_model(self, request):
        try:
            role = request.user.profile.role
        except UserProfile.DoesNotExist:
            role = None
        if role not in (
            UserProfile.Role.ADMIN,
            UserProfile.Role.EXAM_COORDINATOR,
        ):
            return Response(
                {"detail": "Only Admin or Exam Coordinator can train the lab model."},
                status=status.HTTP_403_FORBIDDEN,
            )

        from ml.room_ml import train_online_lab_model

        try:
            result = train_online_lab_model()
        except ValueError as error:
            return Response(
                {"detail": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not result["model_saved"]:
            return Response(
                {
                    "detail": (
                        "Online lab model did not beat its random baseline. "
                        "It was not activated; gather more varied allocations "
                        "and train again."
                    ),
                    **result,
                },
                status=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        return Response({
            "message": "Validated online lab model trained and activated.",
            **result,
        })

    # --------------------------------------------------------
    # EXCEL-BASED STUDENT SEAT ALLOCATION
    # POST /api/allocation/runs/generate-student-seats/
    # --------------------------------------------------------

    @action(
        detail=False,
        methods=["post"],
        url_path="generate-student-seats",
        parser_classes=[MultiPartParser, FormParser],
    )
    def generate_student_seats(self, request):
        excel_file = request.FILES.get("file")

        timetable_entry_id = (
            request.data.get("timetable_entry")
            or request.data.get("timetable_entry_id")
        )

        run_name = str(request.data.get("name") or "").strip()

        if not excel_file:
            return Response(
                {
                    "error": (
                        "Excel file is required "
                        "in the 'file' field."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not timetable_entry_id:
            return Response(
                {"error": "timetable_entry is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not run_name:
            return Response(
                {"error": "name is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            timetable_entry = ExamTimetableEntry.objects.get(
                pk=timetable_entry_id
            )

            if timetable_entry.exam_mode == "ONLINE":
                return Response(
                    {
                        "error": (
                            "Online exams use the registered-student ML "
                            "allocator and selected computer labs. Use the "
                            "standard allocation run action instead."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            result = run_student_allocation(
                excel_file=excel_file,
                timetable_entry=timetable_entry,
                run_name=run_name,
                seat_layout=request.data.get(
                    "seat_layout",
                    "STRAIGHT",
                ),
            )

            return Response(
                result,
                status=status.HTTP_201_CREATED,
            )

        except ExamTimetableEntry.DoesNotExist:
            return Response(
                {"error": "Timetable entry was not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        except ValueError as error:
            return Response(
                {"error": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        except Exception as error:
            return Response(
                {
                    "error": "Student allocation failed.",
                    "details": str(error),
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


# ============================================================
# STUDENT SEAT ALLOCATION VIEWSET
# ============================================================

class StudentSeatAllocationViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = (
        StudentSeatAllocation.objects
        .select_related(
            "allocation_run",
            "allocation_run__timetable_entry",
            "allocation_run__timetable_entry__subject",
            "student",
            "student__department",
            "student__semester",
            "room",
            "room__floor",
            "room__floor__block",
            "room__floor__block__campus",
        )
        .prefetch_related(
            "allocation_run__timetable_entry__room_allocations",
        )
        .all()
        .filter(
            allocation_run__in=AllocationService.get_latest_completed_runs()
        )
        .order_by(
            "allocation_run",
            "room__room_number",
            "seat_number",
        )
    )

    serializer_class = StudentSeatAllocationSerializer
    permission_classes = [IsSeatAllocationViewer]

    def get_queryset(self):
        queryset = super().get_queryset()

        allocation_run = self.request.query_params.get(
            "allocation_run"
        )
        student = self.request.query_params.get("student")
        room = self.request.query_params.get("room")

        if allocation_run:
            queryset = queryset.filter(
                allocation_run_id=allocation_run
            )

        if student:
            queryset = queryset.filter(student_id=student)

        if room:
            queryset = queryset.filter(room_id=room)

        try:
            role = self.request.user.profile.role
        except UserProfile.DoesNotExist:
            role = None

        if role == UserProfile.Role.STUDENT:
            enrollment = (
                StudentRegistrationOTP.objects
                .filter(
                    username__iexact=self.request.user.username,
                    is_verified=True,
                )
                .order_by("-created_at")
                .values_list("enrollment_number", flat=True)
                .first()
            )
            if enrollment:
                return queryset.filter(student__enrollment_number=enrollment)

            profile = UserProfile.objects.filter(user=self.request.user).first()
            email = (self.request.user.email or "").strip()
            mobile = (profile.mobile if profile else "").strip()
            if not email or not mobile:
                return queryset.none()

            matches = Student.objects.filter(
                email__iexact=email,
                mobile=mobile,
                is_active=True,
            ).values_list("id", flat=True)[:2]
            matched_ids = list(matches)
            if len(matched_ids) != 1:
                return queryset.none()
            return queryset.filter(student_id=matched_ids[0])

        if role in (UserProfile.Role.FACULTY, UserProfile.Role.RELIEVER):
            allowed_duties = DutyAssignment.objects.filter(
                faculty__user=self.request.user,
                timetable_entry__exam_mode="ONLINE",
            ).values_list(
                "timetable_entry_id",
                "room_id",
                "duty_type",
            ).distinct()
            allowed_rooms = Q(pk__in=[])
            for timetable_entry_id, room_id, duty_type in allowed_duties:
                if duty_type == "RELIEVER":
                    allowed_rooms |= Q(
                        allocation_run__timetable_entry_id=timetable_entry_id,
                    )
                elif room_id:
                    allowed_rooms |= Q(
                        allocation_run__timetable_entry_id=timetable_entry_id,
                        room_id=room_id,
                    )
            return queryset.filter(allowed_rooms)

        if role not in (
            UserProfile.Role.ADMIN,
            UserProfile.Role.DIRECTOR,
            UserProfile.Role.EXAM_COORDINATOR,
        ):
            return queryset.none()

        return queryset


# ============================================================
# FACULTY DUTY GENERATION
# ============================================================

@api_view(["POST"])
@permission_classes([IsExamOperator])
def generate_duty(request):
    data = request.data

    faculty = data.get("faculty", [])
    rooms = data.get("rooms", [])
    sessions = data.get("sessions", [])
    availability = data.get("availability", [])

    if not faculty:
        return Response(
            {
                "status": "error",
                "message": "Faculty data is required.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not sessions:
        return Response(
            {
                "status": "error",
                "message": "Exam session data is required.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not rooms:
        return Response(
            {
                "status": "error",
                "message": "Room data is required.",
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        allocator = DutyAllocator(
            faculty=faculty,
            rooms=rooms,
            sessions=sessions,
            availability=availability,
        )

        result = allocator.generate()

        return Response(
            result,
            status=status.HTTP_200_OK,
        )

    except Exception as error:
        return Response(
            {
                "status": "error",
                "message": "Duty generation failed.",
                "error": str(error),
            },
            status=status.HTTP_400_BAD_REQUEST,
        )