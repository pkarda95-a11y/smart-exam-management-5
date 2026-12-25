
from datetime import time

from django.db.models import Q

from allocation.models import AllocationRun
from faculty.models import Faculty
from duty_management.models import DutyAssignment, FacultyAvailability


class DutyRuleEngine:
    """Hard rules for exam supervision, reliever and replacement duties."""

    INACTIVE_STATUSES = ("CANCELLED", "REPLACED")

    def __init__(self, timetable_entry):
        self.timetable_entry = timetable_entry
        self.exam_date = timetable_entry.exam_date
        self.session = self._get_session()
        self._unavailable_faculty_ids = None
        self._assigned_faculty_ids = {}
        self._room_branches = {}

    def _get_session(self):
        if self.timetable_entry.start_time < time(13, 0):
            return "MORNING"
        return "AFTERNOON"

    def is_faculty_available(self, faculty):
        """Check full-day and exact-session unavailability."""
        if self._unavailable_faculty_ids is None:
            records = (
                FacultyAvailability.objects.only(
                    "faculty_id",
                    "date",
                    "session",
                    "status",
                    "unavailable_from",
                    "unavailable_until",
                ).filter(
                    date=self.exam_date,
                    status="UNAVAILABLE",
                )
                .filter(
                    Q(session="FULL_DAY") | Q(session=self.session)
                )
            )
            unavailable_ids = set()

            for record in records:
                unavailable_from = record.__dict__.get("unavailable_from")
                unavailable_until = record.__dict__.get("unavailable_until")
                if unavailable_from and unavailable_until:
                    exact_leave_overlaps = (
                        unavailable_from < self.timetable_entry.end_time
                        and unavailable_until > self.timetable_entry.start_time
                    )
                    if exact_leave_overlaps:
                        unavailable_ids.add(record.faculty_id)
                else:
                    unavailable_ids.add(record.faculty_id)

            self._unavailable_faculty_ids = unavailable_ids
        return faculty.pk not in self._unavailable_faculty_ids

    def already_assigned(
        self,
        faculty,
        exclude_assignment_id=None,
        include_current_timetable=False,
    ):
        """
        Check active duties that overlap this exam's time.

        The current timetable is excluded by default for duty
        generation/regeneration. Replacement checks can include it.
        """
        cache_key = (exclude_assignment_id, include_current_timetable)
        assigned_ids = self._assigned_faculty_ids.get(cache_key)
        if assigned_ids is None:
            assignments = DutyAssignment.objects.filter(
                timetable_entry__exam_date=self.exam_date,
                timetable_entry__start_time__lt=(
                    self.timetable_entry.end_time
                ),
                timetable_entry__end_time__gt=(
                    self.timetable_entry.start_time
                ),
            ).exclude(status__in=self.INACTIVE_STATUSES)

            if not include_current_timetable:
                assignments = assignments.exclude(
                    timetable_entry=self.timetable_entry
                )

            if exclude_assignment_id is not None:
                assignments = assignments.exclude(
                    pk=exclude_assignment_id
                )

            assigned_ids = set(
                assignments.values_list(
                    "faculty_id",
                    flat=True,
                ).distinct()
            )
            self._assigned_faculty_ids[cache_key] = assigned_ids

        return faculty.pk in assigned_ids

    def get_room_branches(self, room):
        """Get department IDs of students allocated to this room."""
        if room is None:
            return set()

        if room.pk in self._room_branches:
            return self._room_branches[room.pk]

        allocation_run = (
            AllocationRun.objects
            .filter(
                timetable_entry=self.timetable_entry,
                status="COMPLETED",
            )
            .order_by("-created_at")
            .first()
        )

        if allocation_run is None:
            self._room_branches[room.pk] = set()
            return set()

        branches = set(
            allocation_run.seat_allocations
            .filter(room=room)
            .values_list("student__department_id", flat=True)
            .distinct()
        )
        branches.discard(None)
        self._room_branches[room.pk] = branches
        return branches

    def same_branch_conflict(self, faculty, room):
        """Block a supervisor from supervising their own department."""
        if room is None or faculty.department_id is None:
            return False

        return faculty.department_id in self.get_room_branches(room)

    def is_valid_for_room(
        self,
        faculty,
        room,
        exclude_assignment_id=None,
    ):
        """Apply all hard rules for a supervisor."""
        if not faculty.is_active:
            return False

        if not self.is_faculty_available(faculty):
            return False

        if self.already_assigned(
            faculty,
            exclude_assignment_id=exclude_assignment_id,
        ):
            return False

        if self.same_branch_conflict(faculty, room):
            return False

        return True

    def get_valid_faculty_for_room(self, room):
        """Return eligible supervisors for one room."""
        faculties = Faculty.objects.filter(
            is_active=True
        ).select_related(
            "department"
        ).order_by("id")

        return [
            faculty
            for faculty in faculties
            if self.is_valid_for_room(faculty, room)
        ]

    def get_valid_session_faculty(self):
        """Return eligible relievers for this exam session."""
        faculties = Faculty.objects.filter(
            is_active=True
        ).select_related(
            "department"
        ).order_by("id")

        valid = []

        for faculty in faculties:
            if not self.is_faculty_available(faculty):
                continue

            if self.already_assigned(faculty):
                continue

            valid.append(faculty)

        return valid

    def get_valid_replacement_faculty(
        self,
        room=None,
        exclude_assignment_id=None,
    ):
        """
        Return available replacement candidates.

        A room applies the supervisor department rule.
        No room means reliever-style eligibility.
        Existing active duties in the same exam are also checked.
        """
        faculties = Faculty.objects.filter(
            is_active=True
        ).select_related(
            "department"
        ).order_by("id")

        valid = []

        for faculty in faculties:
            if not self.is_faculty_available(faculty):
                continue

            if self.already_assigned(
                faculty,
                exclude_assignment_id=exclude_assignment_id,
                include_current_timetable=True,
            ):
                continue

            if room is not None:
                if self.same_branch_conflict(faculty, room):
                    continue

            valid.append(faculty)

        return valid
