
from django.db import transaction

from allocation.models import AllocationRun
from duty_management.models import DutyAssignment
from examinations.models import ExamTimetableEntry
from locations.models import Room

from .rule_engine import DutyRuleEngine
from .duty_optimizer import DutyOptimizer


class DutyGenerator:
    """
    Generate examination duties using hard rules and ML ranking.

    Workflow:
        1. Validate room allocations.
        2. Protect existing reported/replacement duties.
        3. Filter faculty using hard rules.
        4. Rank eligible faculty using ML.
        5. Allocate one supervisor per room.
        6. Allocate one reliever per group of up to five supervisors.
        7. Save assignments atomically.
    """

    PROTECTED_STATUSES = (
        "REPORTED",
        "REPLACEMENT_PENDING",
        "REPLACED",
    )

    REGENERATABLE_STATUSES = (
        "ASSIGNED",
    )

    def __init__(self, timetable_entry):
        self.timetable_entry = timetable_entry

    def _get_sitting_entries(self):
        return ExamTimetableEntry.objects.filter(
            exam_session_id=self.timetable_entry.exam_session_id,
            exam_date=self.timetable_entry.exam_date,
            start_time=self.timetable_entry.start_time,
            end_time=self.timetable_entry.end_time,
        ).order_by("pk")

    def _get_sitting_reliever_quota(self, current_room_count):
        cumulative_supervisors = 0
        cumulative_before_current = 0

        for entry in self._get_sitting_entries():
            if (
                entry.exam_mode == "ONLINE"
                and entry.reliever_required is False
            ):
                if entry.pk == self.timetable_entry.pk:
                    return 0
                continue

            if entry.pk == self.timetable_entry.pk:
                cumulative_before_current = cumulative_supervisors
                room_count = current_room_count
            else:
                allocation_run = (
                    AllocationRun.objects
                    .filter(
                        timetable_entry=entry,
                        status="COMPLETED",
                    )
                    .order_by("-created_at", "-pk")
                    .first()
                )
                if allocation_run is None:
                    if entry.pk < self.timetable_entry.pk:
                        raise ValueError(
                            "Complete student allocation for every earlier "
                            "exam in this simultaneous sitting before "
                            "generating duties."
                        )
                    continue
                room_count = (
                    allocation_run.seat_allocations
                    .order_by()
                    .values("room_id")
                    .distinct()
                    .count()
                )

            cumulative_supervisors += room_count

            if entry.pk == self.timetable_entry.pk:
                previous_quota = DutyOptimizer.get_reliever_count(
                    cumulative_before_current
                )
                current_quota = DutyOptimizer.get_reliever_count(
                    cumulative_supervisors
                )
                return current_quota - previous_quota

        return 0

    # =====================================================
    # GET ROOMS
    # =====================================================

    def _get_rooms(self):
        """
        Fetch distinct rooms used by the latest completed student allocation.
        Duplicate room entries are removed.
        """

        allocation_run = (
            AllocationRun.objects
            .filter(
                timetable_entry=self.timetable_entry,
                status="COMPLETED",
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        rooms = []
        if allocation_run:
            room_ids = (
                allocation_run.seat_allocations
                .order_by()
                .values_list("room_id", flat=True)
                .distinct()
            )
            rooms = list(
                Room.objects.filter(pk__in=room_ids)
                .order_by("room_number", "pk")
            )

        if not rooms:
            raise ValueError(
                "No allocated student seats were found for this exam. "
                "Complete student seat allocation before generating duties."
            )

        return rooms

    # =====================================================
    # PROTECT EXISTING DUTIES
    # =====================================================

    def _validate_existing_assignments(self):
        """
        Do not regenerate duties when an existing assignment
        has been reported or has entered a replacement workflow.
        """

        sitting_entry_ids = self._get_sitting_entries().values("pk")
        protected_exists = (
            DutyAssignment.objects
            .filter(
                timetable_entry_id__in=sitting_entry_ids,
                status__in=self.PROTECTED_STATUSES,
            )
            .exists()
        )

        if protected_exists:
            raise ValueError(
                "Duties cannot be regenerated because this exam "
                "contains reported or replacement-workflow "
                "assignments. Resolve the existing duties first."
            )

    # =====================================================
    # VALIDATE ML RESULT
    # =====================================================

    def _validate_result(self, result, rooms):
        """
        Ensure ML output is complete and does not assign
        one faculty member to multiple duties.
        """

        if not isinstance(result, dict):
            raise ValueError(
                "Duty optimizer returned an invalid result."
            )

        supervisors = result.get("supervisors")
        relievers = result.get("relievers")

        if not isinstance(supervisors, list):
            raise ValueError(
                "Duty optimizer did not return supervisor allocations."
            )

        if not isinstance(relievers, list):
            raise ValueError(
                "Duty optimizer did not return reliever allocations."
            )

        if len(supervisors) != len(rooms):
            raise ValueError(
                "Duty generation must assign exactly one "
                "supervisor to every allocated room."
            )

        supervisor_faculty_ids = []
        supervisor_room_ids = []

        for item in supervisors:
            faculty = item.get("faculty")
            room = item.get("room")

            if faculty is None or room is None:
                raise ValueError(
                    "A supervisor allocation is missing its "
                    "faculty member or room."
                )

            if room.pk not in {
                allocated_room.pk for allocated_room in rooms
            }:
                raise ValueError(
                    "A supervisor was assigned to a room "
                    "not allocated for this examination."
                )

            supervisor_faculty_ids.append(faculty.pk)
            supervisor_room_ids.append(room.pk)

        expected_room_ids = {room.pk for room in rooms}

        if set(supervisor_room_ids) != expected_room_ids:
            raise ValueError(
                "Supervisor allocations do not match the "
                "allocated examination rooms."
            )

        if len(supervisor_room_ids) != len(set(supervisor_room_ids)):
            raise ValueError(
                "A room has been assigned more than one supervisor."
            )

        if len(supervisor_faculty_ids) != len(
            set(supervisor_faculty_ids)
        ):
            raise ValueError(
                "A faculty member cannot supervise multiple rooms "
                "in the same examination."
            )

        reliever_faculty_ids = []

        for item in relievers:
            faculty = item.get("faculty")

            if faculty is None:
                raise ValueError(
                    "A reliever allocation is missing its faculty member."
                )

            reliever_faculty_ids.append(faculty.pk)

        if len(reliever_faculty_ids) != len(
            set(reliever_faculty_ids)
        ):
            raise ValueError(
                "A faculty member cannot be allocated as reliever "
                "more than once."
            )

        if set(supervisor_faculty_ids) & set(reliever_faculty_ids):
            raise ValueError(
                "A faculty member cannot be both supervisor "
                "and reliever for the same examination."
            )

        return supervisors, relievers

    # =====================================================
    # GENERATE DUTIES
    # =====================================================

    @transaction.atomic
    def generate(self):
        """
        Generate and save all assignments in one transaction.

        If any validation or database operation fails,
        the transaction rolls back.
        """

        sitting_entry_ids = self._get_sitting_entries().values("pk")
        list(
            DutyAssignment.objects
            .select_for_update()
            .filter(
                timetable_entry_id__in=sitting_entry_ids
            )
            .values_list("pk", flat=True)
        )

        # 1. Get allocated rooms.
        rooms = self._get_rooms()

        # 2. Preserve reported and replacement-workflow duties.
        self._validate_existing_assignments()

        # 3. Create the hard-rule engine.
        rule_engine = DutyRuleEngine(
            self.timetable_entry
        )

        # 4. Create the ML optimizer.
        optimizer = DutyOptimizer(
            timetable_entry=self.timetable_entry,
            rooms=rooms,
            rule_engine=rule_engine,
        )

        # 5. Allocate this entry's share of the simultaneous-sitting quota.
        required_relievers = self._get_sitting_reliever_quota(
            len(rooms)
        )
        result = optimizer.optimize(
            required_relievers=required_relievers,
        )

        supervisors, relievers = self._validate_result(
            result,
            rooms,
        )
        if len(relievers) != required_relievers:
            raise ValueError(
                "Duty generation did not meet this sitting's "
                "required reliever quota."
            )

        # 6. Remove only regeneratable assignments.
        # Cancelled and historical replacement records remain.
        DutyAssignment.objects.filter(
            timetable_entry=self.timetable_entry,
            status__in=self.REGENERATABLE_STATUSES,
        ).delete()

        created_assignments = []

        # 7. Save supervisors.
        for item in supervisors:
            assignment = DutyAssignment.objects.create(
                timetable_entry=self.timetable_entry,
                faculty=item["faculty"],
                duty_type="SUPERVISOR",
                room=item["room"],
                status="ASSIGNED",
                ml_features=item.get("features", {}),
            )

            created_assignments.append(
                {
                    "assignment": assignment,
                    "faculty": item["faculty"],
                    "room": item["room"],
                    "duty_type": "SUPERVISOR",
                    "score": item.get("score"),
                }
            )

        # 8. Save relievers.
        for item in relievers:
            assignment = DutyAssignment.objects.create(
                timetable_entry=self.timetable_entry,
                faculty=item["faculty"],
                duty_type="RELIEVER",
                room=None,
                status="ASSIGNED",
                ml_features=item.get("features", {}),
            )

            created_assignments.append(
                {
                    "assignment": assignment,
                    "faculty": item["faculty"],
                    "room": None,
                    "duty_type": "RELIEVER",
                    "score": item.get("score"),
                }
            )

        # 9. Return the generated assignments.
        return {
            "timetable_entry_id": self.timetable_entry.pk,
            "supervisor_count": len(supervisors),
            "reliever_count": len(relievers),
            "total_assignments": len(created_assignments),
            "assignments": created_assignments,
        }
