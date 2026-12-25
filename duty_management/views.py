from datetime import time

from django.db import transaction
from django.db.utils import OperationalError, ProgrammingError
from django.utils import timezone
from django.utils.dateparse import parse_time
from django.db.models import Q

from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import IsAuthenticated

from accounts.models import UserProfile
from faculty.models import Faculty
from allocation.models import AllocationRun
from examinations.models import ExamTimetableEntry
from duty_management.models import (
    FacultyAvailability,
    DutyAssignment,
    FacultyDutyFeedback,
    ReplacementRequest,
)
from duty_management.ml.faculty_duty_ml import FacultyDutyML

from .services.duty_generator import DutyGenerator
from .services.rule_engine import DutyRuleEngine


# =========================================================
# HELPERS
# =========================================================

def get_role(user):
    if not user or not user.is_authenticated:
        return None

    return UserProfile.objects.filter(
        user=user,
        is_active=True,
    ).values_list("role", flat=True).first()


def require_coordinator(request):
    return get_role(request.user) in ("ADMIN", "EXAM_COORDINATOR")


def get_faculty_for_user(user):
    """Find faculty only through the explicitly linked user account."""
    if not user or not user.is_authenticated:
        return None

    return Faculty.objects.filter(
        user_id=user.pk,
        is_active=True,
    ).select_related("department").first()

def faculty_display_name(faculty):
    if faculty is None:
        return ""

    return (
        f"{faculty.first_name} "
        f"{faculty.last_name or ''}"
    ).strip()


def get_session_from_timetable(timetable):
    return (
        "MORNING"
        if timetable.start_time.hour < 13
        else "AFTERNOON"
    )


def assignment_to_dict(
    assignment,
    reveal_sensitive=True,
    include_ml_feedback=False,
):
    faculty = assignment.faculty
    timetable = assignment.timetable_entry

    data = {
        "id": assignment.id,
        "timetable_entry_id": timetable.id,
        "faculty_id": faculty.id,
        "employee_id": faculty.employee_id,
        "faculty_name": faculty_display_name(faculty),
        "department": (
            faculty.department.department_name
            if faculty.department else ""
        ),
        "status": assignment.status,
        "exam_date": timetable.exam_date,
        "date": timetable.exam_date,
        "start_time": timetable.start_time,
        "end_time": timetable.end_time,
        "reporting_time": timetable.faculty_reporting_time,
        "faculty_reporting_time": timetable.faculty_reporting_time,
        "subject": timetable.subject.subject_name,
        "subject_code": timetable.subject.subject_code,
        "exam_type": timetable.exam_type,
        "exam_mode": timetable.exam_mode,

        "session": get_session_from_timetable(timetable),
        "role_revealed": assignment.status == "REPORTED",
        "duty_type": None,
        "room": None,
        "reported_at": assignment.reported_at,
    }

    # Duty type and room details remain hidden until reporting.
    if reveal_sensitive or assignment.status == "REPORTED":
        data["duty_type"] = assignment.duty_type
        data["room"] = (
            {
                "id": assignment.room.id,
                "room_number": assignment.room.room_number,
                "room_name": assignment.room.room_name,
                "location_code": assignment.room.location_code,
            }
            if assignment.room else None
        )
        if include_ml_feedback:
            data["ml_feedback_eligible"] = assignment.status not in (
                "CANCELLED",
                "REPLACED",
            )
            try:
                data["suitability_rating"] = assignment.ml_feedback.rating
            except FacultyDutyFeedback.DoesNotExist:
                data["suitability_rating"] = None

    return data


def get_assignment_queryset():
    return DutyAssignment.objects.select_related(
        "faculty",
        "faculty__department",
        "timetable_entry",
        "timetable_entry__subject",
        "room",
        "ml_feedback",
    )




def faculty_not_found_response():
    return Response(
        {
            "detail": (
                "Faculty profile not found. The logged-in account "
                "must be linked to its correct Faculty record."
            )
        },
        status=status.HTTP_404_NOT_FOUND,
    )


# =========================================================
# COORDINATOR DASHBOARD
# =========================================================

class CoordinatorDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        return Response({
            "total_faculty": Faculty.objects.filter(
                is_active=True
            ).count(),
            "total_timetables": ExamTimetableEntry.objects.count(),
            "total_assignments": DutyAssignment.objects.count(),
            "assigned_count": DutyAssignment.objects.filter(
                status="ASSIGNED"
            ).count(),
            "reported_count": DutyAssignment.objects.filter(
                status="REPORTED"
            ).count(),
            "replacement_pending": DutyAssignment.objects.filter(
                status="REPLACEMENT_PENDING"
            ).count(),
        })


# =========================================================
# FACULTY AVAILABILITY
# =========================================================

class FacultyAvailabilityAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        records = FacultyAvailability.objects.select_related(
            "faculty",
            "faculty__department",
        )

        if not require_coordinator(request):
            faculty = get_faculty_for_user(request.user)

            if faculty is None:
                return faculty_not_found_response()

            records = records.filter(faculty=faculty)

        records = records.order_by("date", "session", "faculty_id")

        try:
            records = list(records)
        except (OperationalError, ProgrammingError):
            records = list(records.only(
                "id",
                "faculty",
                "date",
                "session",
                "status",
                "reason",
                "is_emergency",
                "created_at",
                "updated_at",
            ))

        return Response([
            {
                "id": record.id,
                "faculty_id": record.faculty_id,
                "faculty_name": faculty_display_name(record.faculty),
                "employee_id": record.faculty.employee_id,
                "department": (
                    record.faculty.department.department_name
                    if record.faculty.department else ""
                ),
                "date": record.date,
                "session": record.session,
                "status": record.status,
                "reason": record.reason,
                "is_emergency": record.is_emergency,
                "unavailable_from": record.__dict__.get("unavailable_from"),
                "unavailable_until": record.__dict__.get("unavailable_until"),
            }
            for record in records
        ])

    def post(self, request):
        if require_coordinator(request):
            faculty_id = request.data.get("faculty_id")
            if not faculty_id:
                return Response(
                    {"detail": "faculty_id is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                faculty = Faculty.objects.get(
                    pk=faculty_id,
                    is_active=True,
                )
            except (Faculty.DoesNotExist, ValueError, TypeError):
                return Response(
                    {"detail": "Active faculty member not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            faculty = get_faculty_for_user(request.user)

            if faculty is None:
                return faculty_not_found_response()

        date = request.data.get("date")
        session = request.data.get("session", "FULL_DAY")
        reason = (request.data.get("reason") or "").strip()
        unavailable_from = parse_time(str(request.data.get("unavailable_from") or ""))
        unavailable_until = parse_time(str(request.data.get("unavailable_until") or ""))

        if not date:
            return Response(
                {"detail": "date is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if session not in ("FULL_DAY", "MORNING", "AFTERNOON"):
            return Response(
                {"detail": "Invalid session."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if bool(request.data.get("unavailable_from")) != bool(request.data.get("unavailable_until")):
            return Response(
                {"detail": "Both unavailable-from and unavailable-until times are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if unavailable_from and unavailable_until and unavailable_until <= unavailable_from:
            return Response(
                {"detail": "Unavailable-until must be later than unavailable-from."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if (
            (request.data.get("unavailable_from") and unavailable_from is None)
            or (request.data.get("unavailable_until") and unavailable_until is None)
        ):
            return Response(
                {"detail": "Invalid unavailable time format."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        defaults = {
            "status": "UNAVAILABLE",
            "reason": reason,
            "is_emergency": False,
            "unavailable_from": unavailable_from,
            "unavailable_until": unavailable_until,
        }
        try:
            record, created = FacultyAvailability.objects.update_or_create(
                faculty=faculty,
                date=date,
                session=session,
                defaults=defaults,
            )
        except (OperationalError, ProgrammingError):
            defaults.pop("unavailable_from", None)
            defaults.pop("unavailable_until", None)
            record, created = FacultyAvailability.objects.update_or_create(
                faculty=faculty,
                date=date,
                session=session,
                defaults=defaults,
            )

        return Response(
            {
                "message": "Availability marked unavailable.",
                "id": record.id,
                "created": created,
            },
            status=(
                status.HTTP_201_CREATED
                if created else status.HTTP_200_OK
            ),
        )


# =========================================================
# GENERATE DUTY
# =========================================================

class GenerateDutyAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        timetable_entry_id = request.data.get("timetable_entry_id")

        if not timetable_entry_id:
            return Response(
                {"detail": "timetable_entry_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            timetable = ExamTimetableEntry.objects.select_related(
                "subject"
            ).get(id=timetable_entry_id)
        except ExamTimetableEntry.DoesNotExist:
            return Response(
                {"detail": "Timetable entry not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        try:
            result = DutyGenerator(timetable).generate()
        except ValueError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            return Response(
                {
                    "detail": (
                        "Duty generation failed. Check backend logs."
                    )
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        assignments = []

        for item in result["assignments"]:
            assignment = item["assignment"]

            assignments.append({
                "id": assignment.id,
                "employee_id": assignment.faculty.employee_id,
                "faculty_name": faculty_display_name(
                    assignment.faculty
                ),
                "department": (
                    assignment.faculty.department.department_name
                    if assignment.faculty.department else ""
                ),
                "duty_type": assignment.duty_type,
                "room": (
                    assignment.room.room_number
                    if assignment.room else None
                ),
                "ml_score": round(float(item["score"]), 2),
                "status": assignment.status,
            })

        return Response({
            "message": "Duty generated successfully.",
            "timetable_entry_id": timetable.id,
            "subject": timetable.subject.subject_name,
            "exam_date": timetable.exam_date,
            "start_time": timetable.start_time,
            "end_time": timetable.end_time,
            "session": get_session_from_timetable(timetable),
            "supervisor_count": result["supervisor_count"],
            "reliever_count": result["reliever_count"],
            "total_assignments": result["total_assignments"],
            "assignments": assignments,
        })


# =========================================================
# RECONCILE DUTIES WITH LATEST ROOM ALLOCATION
# =========================================================

class ReconcileDutyAllocationAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        timetable_entry_id = request.data.get("timetable_entry_id")
        if not timetable_entry_id:
            return Response(
                {"detail": "timetable_entry_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            timetable = ExamTimetableEntry.objects.select_related(
                "subject"
            ).get(pk=timetable_entry_id)
        except ExamTimetableEntry.DoesNotExist:
            return Response(
                {"detail": "Timetable entry not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        latest_run = (
            AllocationRun.objects.filter(
                timetable_entry=timetable,
                status="COMPLETED",
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        if latest_run is None:
            return Response(
                {"detail": "Complete student seat allocation first."},
                status=status.HTTP_409_CONFLICT,
            )

        room_ids = set(
            latest_run.seat_allocations
            .values_list("room_id", flat=True)
            .distinct()
        )
        if not room_ids:
            return Response(
                {"detail": "Latest completed allocation contains no rooms."},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            required_relievers = DutyGenerator(
                timetable
            )._get_sitting_reliever_quota(len(room_ids))
        except ValueError as exc:
            return Response(
                {"detail": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        active_assignments = list(
            DutyAssignment.objects.filter(
                timetable_entry=timetable,
            ).exclude(status__in=("CANCELLED", "REPLACED"))
        )

        supervisors = [
            assignment for assignment in active_assignments
            if assignment.duty_type == "SUPERVISOR"
        ]
        relievers = [
            assignment for assignment in active_assignments
            if assignment.duty_type == "RELIEVER"
        ]

        cancelled_ids = []
        kept_supervisor_room_ids = set()
        protected_statuses = ("REPORTED", "REPLACEMENT_PENDING")

        for assignment in sorted(
            supervisors,
            key=lambda item: (
                0 if item.status in protected_statuses else 1,
                item.pk,
            ),
        ):
            room_id = assignment.room_id
            if (
                room_id not in room_ids
                or room_id in kept_supervisor_room_ids
            ):
                DutyAssignment.objects.filter(pk=assignment.pk).update(
                    status="CANCELLED",
                    updated_at=timezone.now(),
                )
                cancelled_ids.append(assignment.pk)
            else:
                kept_supervisor_room_ids.add(room_id)

        kept_reliever_ids = set()
        for assignment in sorted(
            relievers,
            key=lambda item: (
                0 if item.status in protected_statuses else 1,
                item.pk,
            ),
        ):
            if len(kept_reliever_ids) >= required_relievers:
                DutyAssignment.objects.filter(pk=assignment.pk).update(
                    status="CANCELLED",
                    updated_at=timezone.now(),
                )
                cancelled_ids.append(assignment.pk)
            else:
                kept_reliever_ids.add(assignment.pk)

        missing_room_ids = room_ids - kept_supervisor_room_ids
        missing_relievers = required_relievers - len(kept_reliever_ids)

        return Response({
            "message": (
                "Mismatched duty assignments reconciled with the "
                "latest student-room allocation."
            ),
            "cancelled_assignment_ids": cancelled_ids,
            "missing_room_ids": sorted(missing_room_ids),
            "missing_relievers": max(0, missing_relievers),
            "remaining_supervisors": len(kept_supervisor_room_ids),
            "required_supervisors": len(room_ids),
            "remaining_relievers": len(kept_reliever_ids),
            "required_relievers": required_relievers,
        })


# =========================================================
# FREE FACULTY FOR COORDINATOR
# =========================================================

class FreeFacultyAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        date = request.query_params.get("date")
        session = request.query_params.get("session", "MORNING")

        if not date:
            return Response(
                {"detail": "date query parameter is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if session not in ("MORNING", "AFTERNOON", "FULL_DAY"):
            return Response(
                {"detail": "Invalid session."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        faculties = Faculty.objects.filter(
            is_active=True
        ).select_related(
            "department"
        ).order_by("employee_id")

        result = []

        for faculty in faculties:
            unavailable_records = FacultyAvailability.objects.only(
                "faculty_id",
                "date",
                "session",
                "status",
                "unavailable_from",
                "unavailable_until",
            ).filter(
                faculty=faculty,
                date=date,
                status="UNAVAILABLE",
            ).filter(
                Q(session="FULL_DAY") | Q(session=session)
            )

            unavailable = False
            for record in unavailable_records:
                unavailable_from = record.__dict__.get("unavailable_from")
                unavailable_until = record.__dict__.get("unavailable_until")
                if unavailable_from and unavailable_until:
                    if session == "FULL_DAY":
                        unavailable = True
                        break
                    session_start = (
                        time(9, 0)
                        if session == "MORNING"
                        else time(13, 0)
                    )
                    session_end = (
                        time(13, 0)
                        if session == "MORNING"
                        else time(17, 0)
                    )
                    if (
                        unavailable_from < session_end
                        and unavailable_until > session_start
                    ):
                        unavailable = True
                        break
                else:
                    unavailable = True
                    break

            if unavailable:
                continue

            already_assigned = DutyAssignment.objects.filter(
                faculty=faculty,
                timetable_entry__exam_date=date,
                status__in=[
                    "ASSIGNED",
                    "REPORTED",
                    "REPLACEMENT_PENDING",
                ],
            ).exists()

            if already_assigned:
                continue

            result.append({
                "id": faculty.id,
                "employee_id": faculty.employee_id,
                "name": faculty_display_name(faculty),
                "department": (
                    faculty.department.department_name
                    if faculty.department else ""
                ),
            })

        return Response({
            "date": date,
            "session": session,
            "count": len(result),
            "faculty": result,
        })


# =========================================================
# FACULTY TODAY'S DUTY
# =========================================================

class MyDutyScheduleAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignments = get_assignment_queryset().filter(
            faculty=faculty,
            timetable_entry__exam_date=timezone.localdate(),
        ).order_by(
            "timetable_entry__start_time"
        )

        return Response([
            assignment_to_dict(
                assignment,
                reveal_sensitive=False,
            )
            for assignment in assignments
        ])


# =========================================================
# FACULTY FULL TIMETABLE AND SUMMARY
# =========================================================

class FacultyReportAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignments = get_assignment_queryset().filter(
            faculty=faculty
        ).order_by(
            "timetable_entry__exam_date",
            "timetable_entry__start_time",
        )

        supervisor_count = assignments.filter(
            duty_type="SUPERVISOR"
        ).count()

        reported_supervisor_count = assignments.filter(
            duty_type="SUPERVISOR",
            status="REPORTED",
        ).count()

        data = [
            assignment_to_dict(
                assignment,
                reveal_sensitive=False,
            )
            for assignment in assignments
        ]

        return Response({
            "faculty": {
                "id": faculty.id,
                "employee_id": faculty.employee_id,
                "name": faculty_display_name(faculty),
                "department": (
                    faculty.department.department_name
                    if faculty.department else ""
                ),
                "email": faculty.email,
                "mobile": faculty.mobile,
                "designation": faculty.designation,
            },
            "summary": {
                "total_supervision": supervisor_count,
                "reported_supervision": reported_supervisor_count,
                "remaining_supervision": (
                    supervisor_count - reported_supervisor_count
                ),
                "total_assignments": assignments.count(),
                "supervisor": supervisor_count,
                "reliever": assignments.filter(
                    duty_type="RELIEVER"
                ).count(),
                "reported": assignments.filter(
                    status="REPORTED"
                ).count(),
            },
            "assignments": data,
        })


# =========================================================
# ELIGIBLE REPLACEMENT FACULTY
# =========================================================

class MyFreeFacultyAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignment_id = request.query_params.get("assignment_id")

        if not assignment_id:
            return Response(
                {"detail": "assignment_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            assignment = get_assignment_queryset().get(
                id=assignment_id,
                faculty=faculty,
            )
        except (
            DutyAssignment.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Duty assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        candidates = get_valid_replacement_candidates(
            assignment,
            faculty,
        )

        return Response({
            "assignment_id": assignment.id,
            "count": len(candidates),
            "faculty": [
                {
                    "id": candidate.id,
                    "employee_id": candidate.employee_id,
                    "name": faculty_display_name(candidate),
                    "department": (
                        candidate.department.department_name
                        if candidate.department else ""
                    ),
                }
                for candidate in candidates
            ],
        })


# =========================================================
# EMERGENCY LEAVE
# =========================================================

class EmergencyLeaveAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignment_id = request.data.get("assignment_id")
        reason = (request.data.get("reason") or "").strip()

        if not assignment_id or not reason:
            return Response(
                {
                    "detail": (
                        "assignment_id and emergency leave reason "
                        "are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            assignment = (
                get_assignment_queryset()
                .select_for_update()
                .get(id=assignment_id, faculty=faculty)
            )
        except (
            DutyAssignment.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Duty assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if assignment.status not in (
            "ASSIGNED",
            "REPLACEMENT_PENDING",
        ):
            return Response(
                {
                    "detail": (
                        "Emergency leave cannot be requested "
                        "for this duty."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        timetable = assignment.timetable_entry
        session = get_session_from_timetable(timetable)

        emergency_defaults = {
            "status": "UNAVAILABLE",
            "reason": reason,
            "is_emergency": True,
            "unavailable_from": timetable.start_time,
            "unavailable_until": timetable.end_time,
        }
        try:
            FacultyAvailability.objects.update_or_create(
                faculty=faculty,
                date=timetable.exam_date,
                session=session,
                defaults=emergency_defaults,
            )
        except (OperationalError, ProgrammingError):
            emergency_defaults.pop("unavailable_from", None)
            emergency_defaults.pop("unavailable_until", None)
            FacultyAvailability.objects.update_or_create(
                faculty=faculty,
                date=timetable.exam_date,
                session=session,
                defaults=emergency_defaults,
            )

        assignment.status = "REPLACEMENT_PENDING"
        assignment.save(
            update_fields=["status", "updated_at"]
        )

        return Response(
            {
                "message": (
                    "Emergency leave recorded. "
                    "Coordinator action is required."
                ),
                "emergency_leave": {
                    "faculty_id": faculty.id,
                    "employee_id": faculty.employee_id,
                    "faculty_name": faculty_display_name(faculty),
                    "reason": reason,
                    "is_emergency": True,
                },
                "assignment": assignment_to_dict(
                    assignment,
                    reveal_sensitive=True,
                ),
                "status": assignment.status,
            },
            status=status.HTTP_200_OK,
        )

# =========================================================
# SEND REPLACEMENT REQUEST
# =========================================================

class ReplacementRequestAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignment_id = request.data.get("assignment_id")
        requested_to_id = (
            request.data.get("requested_to")
            or request.data.get("replacement_faculty_id")
        )
        reason = (request.data.get("reason") or "").strip()

        if not assignment_id or not requested_to_id or not reason:
            return Response(
                {
                    "detail": (
                        "assignment_id, requested_to and reason "
                        "are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            assignment = get_assignment_queryset().select_for_update().get(
                id=assignment_id,
                faculty=faculty,
            )
        except (
            DutyAssignment.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Duty assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if assignment.status not in (
            "ASSIGNED",
            "REPLACEMENT_PENDING",
        ):
            return Response(
                {"detail": "This assignment cannot be replaced."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            requested_to = Faculty.objects.select_related(
                "department"
            ).get(
                id=requested_to_id,
                is_active=True,
            )
        except (
            Faculty.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Replacement faculty not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        valid_candidates = get_valid_replacement_candidates(
            assignment,
            faculty,
        )
        valid_ids = {
            candidate.id for candidate in valid_candidates
        }

        if requested_to.id not in valid_ids:
            return Response(
                {
                    "detail": (
                        "Selected faculty is not eligible "
                        "for this replacement."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        pending_exists = ReplacementRequest.objects.filter(
            duty_assignment=assignment,
            status="PENDING",
        ).exists()

        if pending_exists:
            return Response(
                {
                    "detail": (
                        "A replacement request is already pending."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        replacement = ReplacementRequest.objects.create(
            duty_assignment=assignment,
            requested_by=faculty,
            requested_to=requested_to,
            reason=reason,
            status="PENDING",
        )

        assignment.status = "REPLACEMENT_PENDING"
        assignment.save(
            update_fields=["status", "updated_at"]
        )

        return Response(
            {
                "message": "Replacement request sent.",
                "replacement_request_id": replacement.id,
                "assignment_id": assignment.id,
                "requested_to": requested_to.employee_id,
                "status": replacement.status,
            },
            status=status.HTTP_201_CREATED,
        )


# =========================================================
# REPLACEMENT INBOX
# =========================================================

class ReplacementInboxAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        replacement_requests = ReplacementRequest.objects.filter(
            requested_to=faculty,
            status="PENDING",
        ).select_related(
            "requested_by",
            "duty_assignment",
            "duty_assignment__timetable_entry",
            "duty_assignment__timetable_entry__subject",
        ).order_by("-created_at")

        data = []

        for replacement in replacement_requests:
            assignment = replacement.duty_assignment
            timetable = assignment.timetable_entry

            data.append({
                "id": replacement.id,
                "reason": replacement.reason,
                "status": replacement.status,
                "created_at": replacement.created_at,
                "requested_by": {
                    "employee_id": (
                        replacement.requested_by.employee_id
                    ),
                    "name": faculty_display_name(
                        replacement.requested_by
                    ),
                },
                "assignment": {
                    "id": assignment.id,
                    "date": timetable.exam_date,
                    "start_time": timetable.start_time,
                    "end_time": timetable.end_time,
                    "subject": (
                        timetable.subject.subject_name
                        if timetable.subject else ""
                    ),
                    "duty_type": assignment.duty_type,
                },
            })

        return Response({
            "count": len(data),
            "requests": data,
        })


# =========================================================
# ACCEPT OR DECLINE REPLACEMENT
# =========================================================

class ReplacementResponseAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        request_id = request.data.get(
            "replacement_request_id"
        )
        decision = (
            request.data.get("decision") or ""
        ).upper()

        if not request_id:
            return Response(
                {
                    "detail": (
                        "replacement_request_id is required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if decision not in ("ACCEPT", "DECLINE"):
            return Response(
                {
                    "detail": (
                        "decision must be ACCEPT or DECLINE."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            replacement = (
                ReplacementRequest.objects
                .select_for_update()
                .select_related(
                    "duty_assignment",
                    "duty_assignment__timetable_entry",
                    "duty_assignment__room",
                    "requested_by",
                    "requested_to",
                )
                .get(
                    id=request_id,
                    requested_to=faculty,
                )
            )
        except (
            ReplacementRequest.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Replacement request not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if replacement.status != "PENDING":
            return Response(
                {
                    "detail": (
                        "This request is no longer pending."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignment = replacement.duty_assignment

        if assignment.status != "REPLACEMENT_PENDING":
            return Response(
                {
                    "detail": (
                        "This assignment is no longer "
                        "awaiting replacement."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if decision == "DECLINE":
            replacement.status = "DECLINED"
            replacement.responded_at = timezone.now()
            replacement.save(
                update_fields=["status", "responded_at"]
            )

            return Response({
                "message": "Replacement request declined.",
                "status": "DECLINED",
                "assignment_status": assignment.status,
            })

        candidates = get_valid_replacement_candidates(
            assignment,
            replacement.requested_by,
        )
        valid_ids = {
            candidate.id for candidate in candidates
        }

        if faculty.id not in valid_ids:
            return Response(
                {
                    "detail": (
                        "You are no longer eligible for this duty."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        old_faculty = assignment.faculty

        assignment.faculty = faculty
        assignment.status = "ASSIGNED"
        assignment.reported_at = None
        assignment.save(
            update_fields=[
                "faculty",
                "status",
                "reported_at",
                "updated_at",
            ]
        )

        replacement.status = "ACCEPTED"
        replacement.responded_at = timezone.now()
        replacement.save(
            update_fields=["status", "responded_at"]
        )

        return Response({
            "message": "Replacement accepted successfully.",
            "assignment_id": assignment.id,
            "old_faculty": old_faculty.employee_id,
            "new_faculty": faculty.employee_id,
            "status": assignment.status,
        })


# =========================================================
# FACULTY REPORTED DUTIES - READ ONLY
# =========================================================

class MyReportedDutiesAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        faculty = get_faculty_for_user(request.user)

        if faculty is None:
            return faculty_not_found_response()

        assignments = get_assignment_queryset().filter(
            faculty=faculty,
            status="REPORTED",
        ).order_by(
            "-timetable_entry__exam_date",
            "timetable_entry__start_time",
        )

        data = [
            assignment_to_dict(
                assignment,
                reveal_sensitive=True,
            )
            for assignment in assignments
        ]

        return Response({
            "count": len(data),
            "assignments": data,
        })

    def post(self, request):
        return Response(
            {
                "detail": (
                    "Faculty cannot report their own duty. "
                    "Only the Exam Coordinator or Admin can "
                    "confirm reporting."
                )
            },
            status=status.HTTP_403_FORBIDDEN,
        )


# =========================================================
# COORDINATOR REPORT AND REPORTING CONFIRMATION
# =========================================================



# =========================================================
# COORDINATOR REPLACEMENT MANAGEMENT
# =========================================================

class CoordinatorReplacementAPIView(APIView):
    """
    GET: List duties awaiting replacement and eligible faculty.
    POST: Assign an eligible replacement to a pending duty.
    """
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignments = get_assignment_queryset().filter(
            status="REPLACEMENT_PENDING"
        ).order_by(
            "timetable_entry__exam_date",
            "timetable_entry__start_time",
            "id",
        )

        results = []

        for assignment in assignments:
            timetable = assignment.timetable_entry
            old_faculty = assignment.faculty
            room = assignment.room

            candidates = get_valid_replacement_candidates(
                assignment,
                old_faculty,
            )

            emergency_leave = FacultyAvailability.objects.only(
                "faculty_id",
                "date",
                "session",
                "status",
                "reason",
                "is_emergency",
                "updated_at",
            ).filter(
                faculty=old_faculty,
                date=timetable.exam_date,
                status="UNAVAILABLE",
                is_emergency=True,
            ).filter(
                Q(session="FULL_DAY")
                | Q(session=get_session_from_timetable(timetable))
            ).order_by("-updated_at", "-pk").first()

            replacement_history = []
            for replacement in assignment.replacement_requests.select_related(
                "requested_by",
                "requested_to",
            ).order_by("-created_at"):
                replacement_history.append({
                    "id": replacement.id,
                    "status": replacement.status,
                    "reason": replacement.reason,
                    "created_at": replacement.created_at,
                    "responded_at": replacement.responded_at,
                    "requested_by": {
                        "id": replacement.requested_by_id,
                        "employee_id": replacement.requested_by.employee_id,
                        "name": faculty_display_name(replacement.requested_by),
                    },
                    "requested_to": {
                        "id": replacement.requested_to_id,
                        "employee_id": replacement.requested_to.employee_id,
                        "name": faculty_display_name(replacement.requested_to),
                    },
                })

            results.append({
                "assignment_id": assignment.id,
                "status": assignment.status,
                "duty_type": assignment.duty_type,
                "exam_date": timetable.exam_date,
                "start_time": timetable.start_time,
                "end_time": timetable.end_time,
                "session": get_session_from_timetable(timetable),
                "subject": (
                    timetable.subject.subject_name
                    if getattr(timetable, "subject", None)
                    else ""
                ),
                "room": (
                    {
                        "id": room.id,
                        "room_number": room.room_number,
                        "room_name": room.room_name,
                    }
                    if room else None
                ),
                "current_faculty": {
                    "id": old_faculty.id,
                    "employee_id": old_faculty.employee_id,
                    "name": faculty_display_name(old_faculty),
                },
                "eligible_replacements": [
                    {
                        "id": faculty.id,
                        "employee_id": faculty.employee_id,
                        "name": faculty_display_name(faculty),
                        "department": (
                            faculty.department.department_name
                            if faculty.department else ""
                        ),
                    }
                    for faculty in candidates
                ],
                "eligible_replacement_count": len(candidates),
                "emergency_leave": (
                    {
                        "reason": emergency_leave.reason,
                        "is_emergency": True,
                        "session": emergency_leave.session,
                        "updated_at": emergency_leave.updated_at,
                    }
                    if emergency_leave else None
                ),
                "replacement_history": replacement_history,
            })

        return Response({
            "count": len(results),
            "pending_replacements": results,
        })

    @transaction.atomic
    def post(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignment_id = request.data.get("assignment_id")
        replacement_faculty_id = (
            request.data.get("replacement_faculty_id")
            or request.data.get("replacement_faculty")
        )

        if not assignment_id or not replacement_faculty_id:
            return Response(
                {
                    "detail": (
                        "assignment_id and replacement_faculty_id "
                        "are required."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            assignment = (
                get_assignment_queryset()
                .select_for_update()
                .get(id=assignment_id)
            )
        except (
            DutyAssignment.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Duty assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if assignment.status != "REPLACEMENT_PENDING":
            return Response(
                {
                    "detail": (
                        "This duty is not awaiting replacement."
                    ),
                    "current_status": assignment.status,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            replacement_faculty = (
                Faculty.objects
                .select_related("department")
                .get(
                    id=replacement_faculty_id,
                    is_active=True,
                )
            )
        except (
            Faculty.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {
                    "detail": (
                        "Active replacement faculty was not found."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        old_faculty = assignment.faculty

        eligible_candidates = get_valid_replacement_candidates(
            assignment,
            old_faculty,
        )
        eligible_ids = {
            faculty.id for faculty in eligible_candidates
        }

        if replacement_faculty.id not in eligible_ids:
            return Response(
                {
                    "detail": (
                        "Selected faculty is not eligible. "
                        "Check availability, overlapping duties "
                        "and the supervisor department/room rule."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignment.faculty = replacement_faculty
        assignment.status = "ASSIGNED"
        assignment.reported_at = None
        assignment.save(
            update_fields=[
                "faculty",
                "status",
                "reported_at",
                "updated_at",
            ]
        )

        # Close outstanding requests for this same duty so they
        # cannot later replace the newly assigned faculty.
        ReplacementRequest.objects.filter(
            duty_assignment=assignment,
            status="PENDING",
        ).update(
            status="CANCELLED",
            responded_at=timezone.now(),
        )

        return Response(
            {
                "message": "Replacement assigned successfully.",
                "assignment_id": assignment.id,
                "exam_date": assignment.timetable_entry.exam_date,
                "duty_type": assignment.duty_type,
                "old_faculty": {
                    "id": old_faculty.id,
                    "employee_id": old_faculty.employee_id,
                    "name": faculty_display_name(old_faculty),
                },
                "new_faculty": {
                    "id": replacement_faculty.id,
                    "employee_id": replacement_faculty.employee_id,
                    "name": faculty_display_name(
                        replacement_faculty
                    ),
                },
                "status": assignment.status,
            },
            status=status.HTTP_200_OK,
        )


class CoordinatorDutyReportAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignments = get_assignment_queryset().order_by(
            "timetable_entry__exam_date",
            "timetable_entry__start_time",
            "duty_type",
        )

        timetable_entry_id = request.query_params.get(
            "timetable_entry_id"
        )

        if timetable_entry_id:
            assignments = assignments.filter(
                timetable_entry_id=timetable_entry_id
            )

        data = [
            assignment_to_dict(
                item,
                reveal_sensitive=True,
                include_ml_feedback=True,
            )
            for item in assignments
        ]

        return Response({
            "count": len(data),
            "assignments": data,
        })

    @transaction.atomic
    def post(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignment_id = request.data.get("assignment_id")

        if not assignment_id:
            return Response(
                {"detail": "assignment_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            assignment = (
                get_assignment_queryset()
                .select_for_update()
                .get(id=assignment_id)
            )
        except (
            DutyAssignment.DoesNotExist,
            ValueError,
            TypeError,
        ):
            return Response(
                {"detail": "Duty assignment not found."},
                status=status.HTTP_404_NOT_FOUND,
            )

        if assignment.status != "ASSIGNED":
            return Response(
                {
                    "detail": (
                        "Only an assigned duty can be confirmed "
                        "as reported."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignment.status = "REPORTED"
        assignment.reported_at = timezone.now()
        assignment.save(
            update_fields=[
                "status",
                "reported_at",
                "updated_at",
            ]
        )

        return Response({
            "message": "Faculty reporting confirmed.",
            "assignment": assignment_to_dict(
                assignment,
                reveal_sensitive=True,
                include_ml_feedback=True,
            ),
        })


class CoordinatorDutyFeedbackAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @transaction.atomic
    def post(self, request):
        if not require_coordinator(request):
            return Response(
                {"detail": "Coordinator access required."},
                status=status.HTTP_403_FORBIDDEN,
            )

        assignment_id = request.data.get("assignment_id")
        assignment_ids = request.data.get("assignment_ids")
        rating = request.data.get("rating")
        is_bulk = assignment_ids is not None
        if is_bulk:
            if (
                not isinstance(assignment_ids, list)
                or not assignment_ids
                or len(assignment_ids) > 250
                or any(
                    isinstance(item, bool)
                    or not str(item).isdecimal()
                    for item in assignment_ids
                )
                or len({str(item) for item in assignment_ids})
                != len(assignment_ids)
            ):
                return Response(
                    {
                        "detail": (
                            "assignment_ids must be a unique list of "
                            "1 to 250 assignment IDs."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif not assignment_id:
            return Response(
                {"detail": "assignment_id is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if isinstance(rating, bool) or (
            isinstance(rating, float) and not rating.is_integer()
        ):
            return Response(
                {"detail": "rating must be an integer from 1 to 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            rating = int(rating)
        except (TypeError, ValueError):
            return Response(
                {"detail": "rating must be an integer from 1 to 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if rating < 1 or rating > 5:
            return Response(
                {"detail": "rating must be an integer from 1 to 5."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        assignment_queryset = DutyAssignment.objects.select_for_update()
        if is_bulk:
            assignments = list(
                assignment_queryset.filter(pk__in=assignment_ids)
                .select_related("faculty", "timetable_entry")
                .order_by("pk")
            )
            if len(assignments) != len(assignment_ids):
                return Response(
                    {"detail": "One or more duty assignments were not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        else:
            try:
                assignments = [
                    assignment_queryset.select_related(
                        "faculty",
                        "timetable_entry",
                    ).get(pk=assignment_id)
                ]
            except (
                DutyAssignment.DoesNotExist,
                TypeError,
                ValueError,
            ):
                return Response(
                    {"detail": "Duty assignment not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

        if any(
            assignment.status in ("CANCELLED", "REPLACED")
            for assignment in assignments
        ):
            return Response(
                {
                    "detail": (
                        "Feedback cannot be saved for inactive duties."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        feedback_rows = []
        for assignment in assignments:
            if not assignment.ml_features:
                assignment.ml_features = FacultyDutyML(
                    assignment.faculty,
                    assignment.timetable_entry,
                ).get_features()
                assignment.save(
                    update_fields=["ml_features", "updated_at"],
                )

            feedback, _created = (
                FacultyDutyFeedback.objects.update_or_create(
                    assignment=assignment,
                    defaults={
                        "rating": rating,
                        "submitted_by": request.user,
                    },
                )
            )
            feedback_rows.append({
                "assignment_id": assignment.pk,
                "rating": feedback.rating,
            })
        if is_bulk:
            return Response({
                "count": len(feedback_rows),
                "assignments": feedback_rows,
                "message": "ML suitability feedback saved.",
            })

        return Response({
            **feedback_rows[0],
            "message": "ML suitability feedback saved.",
        })

def get_valid_replacement_candidates(assignment, current_faculty):
    """Return only eligible replacement candidates for this duty."""
    engine = DutyRuleEngine(assignment.timetable_entry)

    # Supervisors need room/department checks.
    # Relievers have no fixed room.
    room = (
        assignment.room
        if assignment.duty_type == "SUPERVISOR"
        else None
    )

    candidates = engine.get_valid_replacement_faculty(
        room=room,
        exclude_assignment_id=assignment.id,
    )

    return [
        candidate
        for candidate in candidates
        if candidate.pk != current_faculty.pk
    ]
