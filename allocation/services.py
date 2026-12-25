
from django.db import transaction
from django.db.models import F, OuterRef, Q, Subquery
from django.utils import timezone

from allocation.models import AllocationRun, StudentSeatAllocation
from allocation.seating import normalize_seat_layout, seat_position_order
from examinations.models import ExamTimetableEntry
from locations.models import Room
from ml.room_ml import has_trained_room_model, predict_room_scores
from students.models import Student


class AllocationService:

    @staticmethod
    def get_latest_completed_runs():
        latest_run_id = (
            AllocationRun.objects.filter(
                timetable_entry_id=OuterRef("timetable_entry_id"),
                status="COMPLETED",
            )
            .order_by("-created_at", "-pk")
            .values("pk")[:1]
        )
        return (
            AllocationRun.objects.filter(status="COMPLETED")
            .annotate(latest_run_id=Subquery(latest_run_id))
            .filter(pk=F("latest_run_id"))
        )

    @staticmethod
    def get_available_rooms(timetable_entry):
        rooms = Room.objects.filter(
            is_active=True,
            is_exam_room=True,
        )
        if timetable_entry.exam_mode == "ONLINE":
            rooms = rooms.filter(
                location_type="LAB",
                exam_mode__in=["ONLINE", "BOTH"],
                internet_available=True,
            )
        else:
            rooms = rooms.filter(
                location_type="CLASSROOM",
                exam_mode__in=["WRITTEN", "BOTH"],
            )

        occupied_room_ids = StudentSeatAllocation.objects.filter(
            allocation_run__in=AllocationService.get_latest_completed_runs(),
            allocation_run__timetable_entry__exam_date=(
                timetable_entry.exam_date
            ),
            allocation_run__timetable_entry__start_time__lt=(
                timetable_entry.end_time
            ),
            allocation_run__timetable_entry__end_time__gt=(
                timetable_entry.start_time
            ),
        ).exclude(
            allocation_run__timetable_entry=timetable_entry
        ).values("room_id")

        rooms = (
            rooms.select_for_update()
            .exclude(pk__in=occupied_room_ids)
        )

        return list(
            rooms.select_related(
                "floor",
                "floor__block",
                "floor__block__campus",
            ).order_by("room_number", "id")
        )

    @staticmethod
    def get_room_capacity(room, timetable_entry):
        if timetable_entry.exam_mode == "ONLINE":
            return min(
                int(room.capacity or 0),
                int(room.computer_count or 0),
            )
        return int(room.capacity or 0)

    @classmethod
    def get_completed_run_issues(cls, allocation_run):
        timetable_entry = allocation_run.timetable_entry
        expected_student_ids = {
            student.pk for student in cls.get_students_for_exam(timetable_entry)
        }
        seat_allocations = list(
            allocation_run.seat_allocations.select_related("room")
            .values_list("student_id", "room_id", "seat_number")
        )
        allocated_student_ids = {
            student_id for student_id, _, _ in seat_allocations
        }
        issues = []

        if allocated_student_ids != expected_student_ids:
            issues.append("eligible student roster changed")

        available_rooms = {
            room.pk: room for room in cls.get_available_rooms(timetable_entry)
        }
        counts_by_room = {}
        labels_by_room = {}
        for _, room_id, seat_number in seat_allocations:
            counts_by_room[room_id] = counts_by_room.get(room_id, 0) + 1
            labels_by_room.setdefault(room_id, set()).add(seat_number)

        for room_id, assigned_count in counts_by_room.items():
            room = available_rooms.get(room_id)
            if room is None:
                issues.append("an assigned room is inactive, ineligible, or occupied")
                continue

            capacity = cls.get_room_capacity(room, timetable_entry)
            if assigned_count > capacity:
                issues.append("an assigned room exceeds its current capacity")
                continue

            valid_seat_labels = set(
                cls.generate_seat_numbers(
                    room,
                    seat_layout=allocation_run.seat_layout,
                    capacity=capacity,
                )
            )
            if not labels_by_room[room_id].issubset(valid_seat_labels):
                issues.append("assigned seat labels exceed the current room capacity")

        if not seat_allocations:
            issues.append("completed run contains no seat assignments")

        return list(dict.fromkeys(issues))

    @staticmethod
    def get_students_for_exam(timetable_entry):
        """
        Get active students explicitly appearing for the subject.
        """
        subject = timetable_entry.subject

        return list(
            Student.objects.filter(is_active=True)
            .filter(
                Q(backlog_subjects=subject)
                | (
                    Q(
                        semester=subject.semester,
                        department=subject.department,
                    )
                    & (
                        Q(appearing_subjects__isnull=True)
                        | Q(appearing_subjects=subject)
                    )
                )
            )
            .distinct()
            .select_related("department", "semester")
            .order_by("department_id", "enrollment_number", "id")
        )

    @staticmethod
    def generate_seat_numbers(
        room,
        seat_layout="STRAIGHT",
        capacity=None,
    ):
        """
        Generate seat labels in the requested room traversal order.
        """
        room_capacity = (
            int(capacity)
            if capacity is not None
            else int(room.capacity or 0)
        )

        if room_capacity <= 0:
            return []

        return [
            f"{room.room_number}-{number}"
            for number in seat_position_order(
                room_capacity,
                seat_layout,
            )
        ]

    @classmethod
    def create_allocation_run(
        cls,
        timetable_entry_id,
        name,
        algorithm="RULE_BASED",
        seat_layout="STRAIGHT",
    ):
        """
        Allocate students to available rooms.

        - Rooms are filled to their imported capacity before opening another.
        - A room occupied by an overlapping exam is never reused.
        - Same-department students may share a room.
        - Allocation is verified before marking the run COMPLETED.
        - Failed allocations are rolled back, and the run is marked FAILED.
        - Existing allocation runs and records are not deleted.
        """

        timetable_entry = ExamTimetableEntry.objects.select_related(
            "subject",
            "exam_session",
        ).get(id=timetable_entry_id)
        seat_layout = normalize_seat_layout(seat_layout)
        name = str(name or "").strip()
        if not name:
            raise ValueError("Allocation run name is required.")
        if len(name) > 150:
            raise ValueError(
                "Allocation run name cannot exceed 150 characters."
            )
        algorithm = str(algorithm or "").strip()
        if not algorithm:
            raise ValueError("Allocation algorithm is required.")
        if len(algorithm) > 100:
            raise ValueError(
                "Allocation algorithm cannot exceed 100 characters."
            )
        is_online_exam = timetable_entry.exam_mode == "ONLINE"
        use_ml = not is_online_exam and has_trained_room_model()
        if is_online_exam:
            run_algorithm = "Online Lab Capacity-Constrained Allocation"
        else:
            run_algorithm = (
                "ML + Constraint-Based Allocation" if use_ml else algorithm
            )

        # Create the run outside the allocation transaction so its
        # FAILED status can be saved if allocation fails.
        allocation_run = AllocationRun.objects.create(
            name=name,
            timetable_entry=timetable_entry,
            algorithm=run_algorithm,
            seat_layout=seat_layout,
            status="RUNNING",
        )

        try:
            with transaction.atomic():
                students = cls.get_students_for_exam(timetable_entry)
                rooms = cls.get_available_rooms(timetable_entry)

                prior_seat_assignments = {}
                prior_allocations = StudentSeatAllocation.objects.filter(
                    allocation_run__in=cls.get_latest_completed_runs(),
                    allocation_run__timetable_entry__exam_date=(
                        timetable_entry.exam_date
                    ),
                    student_id__in=[student.pk for student in students],
                ).exclude(
                    allocation_run__timetable_entry=timetable_entry
                ).values_list("student_id", "room_id", "seat_number")
                for student_id, room_id, seat_number in prior_allocations:
                    prior_seat_assignments.setdefault(student_id, set()).add(
                        (room_id, seat_number)
                    )

                if not students:
                    raise ValueError(
                        "No active students found for this exam."
                    )

                if not rooms:
                    raise ValueError(
                        "No active exam rooms are available for this exam. "
                        "Import or activate eligible rooms, or check whether "
                        "all matching rooms are booked by overlapping exams."
                    )

                room_capacities = {
                    room.pk: cls.get_room_capacity(room, timetable_entry)
                    for room in rooms
                }
                total_capacity = sum(room_capacities.values())

                if total_capacity < len(students):
                    raise ValueError(
                        "Available exam-room capacity is not enough "
                        f"for all students. Students: {len(students)}, "
                        f"available capacity: {total_capacity}."
                    )

                room_seat_labels = {
                    room.pk: cls.generate_seat_numbers(
                        room,
                        seat_layout=seat_layout,
                        capacity=room_capacities[room.pk],
                    )
                    for room in rooms
                }
                room_counts = {room.pk: 0 for room in rooms}
                allocated_count = 0
                active_room = None

                for student in students:
                    if (
                        active_room is None
                        or room_counts[active_room.pk]
                        >= len(room_seat_labels[active_room.pk])
                    ):
                        candidates = [
                            room
                            for room in rooms
                            if room_counts[room.pk]
                            < len(room_seat_labels[room.pk])
                        ]
                        if not candidates:
                            raise ValueError(
                                "No available classroom capacity remains."
                            )

                        if use_ml:
                            student_features = {
                                "department": (
                                    student.department.department_name
                                ),
                                "semester": str(
                                    student.semester.semester_number
                                ),
                                "subject": (
                                    timetable_entry.subject.subject_code
                                ),
                            }
                            room_features = [
                                {
                                    "room": str(room.room_number),
                                    "block": str(
                                        room.floor.block.block_name
                                    ),
                                    "capacity": room_capacities[room.pk],
                                }
                                for room in candidates
                            ]
                            scores = predict_room_scores(
                                student_features,
                                room_features,
                            )
                            if len(scores) != len(candidates):
                                raise ValueError(
                                    "ML room scorer returned an invalid "
                                    "number of scores."
                                )
                            try:
                                scores = [float(score) for score in scores]
                            except (TypeError, ValueError, OverflowError) as error:
                                raise ValueError(
                                    "ML room scorer returned a non-numeric "
                                    "score."
                                ) from error
                            if any(
                                not 0.0 <= score <= 1.0
                                for score in scores
                            ):
                                raise ValueError(
                                    "ML room scorer returned a score "
                                    "outside the valid range."
                                )
                            selected_index = min(
                                range(len(candidates)),
                                key=lambda index: (
                                    -scores[index],
                                    -room_capacities[
                                        candidates[index].pk
                                    ],
                                    candidates[index].pk,
                                ),
                            )
                            active_room = candidates[selected_index]
                        else:
                            active_room = min(
                                candidates,
                                key=lambda candidate: (
                                    -room_capacities[candidate.pk],
                                    candidate.pk,
                                ),
                            )

                    used_student_seats = prior_seat_assignments.setdefault(
                        student.pk,
                        set(),
                    )
                    while (
                        room_counts[active_room.pk]
                        < len(room_seat_labels[active_room.pk])
                    ):
                        candidate_seat = room_seat_labels[active_room.pk][
                            room_counts[active_room.pk]
                        ]
                        if (
                            active_room.pk,
                            candidate_seat,
                        ) not in used_student_seats:
                            break
                        room_counts[active_room.pk] += 1

                    if (
                        room_counts[active_room.pk]
                        >= len(room_seat_labels[active_room.pk])
                    ):
                        candidates = [
                            room
                            for room in rooms
                            if any(
                                (
                                    room.pk,
                                    seat_label,
                                ) not in used_student_seats
                                for seat_label in room_seat_labels[room.pk][
                                    room_counts[room.pk]:
                                ]
                            )
                        ]
                        if not candidates:
                            raise ValueError(
                                "No unallocated bench/seat is available for "
                                f"student {student.enrollment_number} on this exam date."
                            )
                        active_room = min(
                            candidates,
                            key=lambda candidate: (
                                -room_capacities[candidate.pk],
                                candidate.pk,
                            ),
                        )
                        while (
                            room_counts[active_room.pk]
                            < len(room_seat_labels[active_room.pk])
                        ):
                            candidate_seat = room_seat_labels[active_room.pk][
                                room_counts[active_room.pk]
                            ]
                            if (
                                active_room.pk,
                                candidate_seat,
                            ) not in used_student_seats:
                                break
                            room_counts[active_room.pk] += 1

                    seat_number = (
                        room_seat_labels[active_room.pk][
                            room_counts[active_room.pk]
                        ]
                    )
                    used_student_seats.add((active_room.pk, seat_number))
                    StudentSeatAllocation.objects.create(
                        allocation_run=allocation_run,
                        student=student,
                        official_seat_number=student.seat_number,
                        room=active_room,
                        seat_number=seat_number,
                    )
                    room_counts[active_room.pk] += 1
                    allocated_count += 1

                # Verify that every student was allocated.
                if allocated_count != len(students):
                    raise ValueError(
                        "Allocation incomplete: expected "
                        f"{len(students)} students, but allocated "
                        f"{allocated_count}."
                    )

                # Verify records actually saved in the database.
                saved_count = StudentSeatAllocation.objects.filter(
                    allocation_run=allocation_run
                ).count()

                if saved_count != len(students):
                    raise ValueError(
                        "Allocation verification failed: expected "
                        f"{len(students)} records, but found "
                        f"{saved_count}."
                    )

                # Verify that no student was allocated more than once
                # within this allocation run.
                unique_students = (
                    StudentSeatAllocation.objects.filter(
                        allocation_run=allocation_run
                    )
                    .values("student_id")
                    .distinct()
                    .count()
                )

                if unique_students != len(students):
                    raise ValueError(
                        "Allocation verification failed: duplicate "
                        "student allocations were detected."
                    )

                # Mark completed only after all checks pass.
                allocation_run.status = "COMPLETED"
                allocation_run.completed_at = timezone.now()
                allocation_run.save(
                    update_fields=["status", "completed_at"]
                )

            return allocation_run

        except Exception:
            # The atomic block has rolled back before this executes.
            AllocationRun.objects.filter(
                pk=allocation_run.pk
            ).update(status="FAILED")

            raise
