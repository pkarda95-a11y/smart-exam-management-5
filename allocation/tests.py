from io import BytesIO
from unittest.mock import patch
from types import SimpleNamespace
from datetime import timedelta

import pandas as pd
import openpyxl
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework.test import APIRequestFactory, force_authenticate

from accounts.models import StudentRegistrationOTP, UserProfile
from allocation.models import AllocationRun, StudentSeatAllocation
from allocation.seating import SEAT_LAYOUT_CHOICES, seat_position_order
from allocation.services import AllocationService
from allocation.views import (
    AllocationRunViewSet,
    StudentSeatAllocationViewSet,
)
from duty_management.models import DutyAssignment
from examinations.models import (
    ExamRoomAllocation,
    ExamSession,
    ExamTimetableEntry,
)
from faculty.models import Faculty, Subject
from locations.models import Block, Campus, Floor, Room
from ml.allocator import ClassroomAllocator
from ml.database_saver import save_allocations_to_database
from ml.room_ml import (
    build_online_lab_training_data,
    build_synthetic_online_lab_training_data,
    build_synthetic_room_training_data,
    evaluate_room_model,
    has_trained_online_lab_model,
)
from students.models import Department, Semester, Student


class SeatPositionOrderTests(SimpleTestCase):
    def test_straight_layout_preserves_sequential_seat_order(self):
        self.assertEqual(
            seat_position_order(7, "STRAIGHT"),
            [1, 2, 3, 4, 5, 6, 7],
        )

    def test_zigzag_layout_alternates_vertical_direction(self):
        self.assertEqual(
            seat_position_order(7, "ZIGZAG"),
            [1, 4, 7, 5, 2, 3, 6],
        )

    def test_zigzag_layout_covers_all_thirty_seats_once(self):
        seats = seat_position_order(30, "ZIGZAG")

        self.assertEqual(len(seats), 30)
        self.assertEqual(set(seats), set(range(1, 31)))
        self.assertEqual(seats[:6], [1, 6, 11, 16, 21, 26])
        self.assertEqual(seats[6:12], [27, 22, 17, 12, 7, 2])

    def test_zigzag_layout_covers_every_supported_room_capacity(self):
        for layout, _label in SEAT_LAYOUT_CHOICES:
            for capacity in range(1, 31):
                with self.subTest(layout=layout, capacity=capacity):
                    seats = seat_position_order(capacity, layout)
                    self.assertEqual(len(seats), capacity)
                    self.assertEqual(set(seats), set(range(1, capacity + 1)))

    def test_seat_layouts_cover_all_practical_traversal_directions(self):
        self.assertEqual(
            seat_position_order(7, "COLUMN_TOP_DOWN"),
            [1, 4, 7, 2, 5, 3, 6],
        )
        self.assertEqual(
            seat_position_order(7, "COLUMN_BOTTOM_UP"),
            [7, 4, 1, 5, 2, 6, 3],
        )
        self.assertEqual(
            seat_position_order(7, "ZIGZAG_BOTTOM_UP"),
            [7, 4, 1, 2, 5, 6, 3],
        )
        self.assertEqual(
            seat_position_order(7, "ROW_ZIGZAG"),
            [1, 2, 3, 6, 5, 4, 7],
        )
        self.assertEqual(
            seat_position_order(7, "ROW_ZIGZAG_REVERSE"),
            [7, 4, 5, 6, 3, 2, 1],
        )
        self.assertEqual(seat_position_order(7, "REVERSE"), [7, 6, 5, 4, 3, 2, 1])

    def test_room_seat_labels_follow_selected_layout(self):
        room = SimpleNamespace(room_number="A101", capacity=7)

        self.assertEqual(
            AllocationService.generate_seat_numbers(
                room,
                seat_layout="ZIGZAG",
            ),
            [
                "A101-1",
                "A101-4",
                "A101-7",
                "A101-5",
                "A101-2",
                "A101-3",
                "A101-6",
            ],
        )

    def test_unknown_layout_is_rejected(self):
        with self.assertRaisesMessage(
            ValueError,
            "Choose a supported seat layout:",
        ):
            seat_position_order(10, "DIAGONAL")


class ClassroomAllocatorTests(SimpleTestCase):
    def setUp(self):
        self.students = [
            {
                "EnrollmentNo": f"ENR-{number}",
                "SeatNo": f"MSBTE-{number}",
                "Name": f"Student {number}",
                "Dept": "Mechanical",
            }
            for number in range(1, 4)
        ]
        self.rooms = [
            {"block": "A", "room": "101", "capacity": 4},
        ]

    @patch("ml.allocator._room_ml_scores", return_value=[None])
    def test_allocator_applies_zigzag_seat_order(self, _ml_score):
        allocations = ClassroomAllocator(
            self.rooms,
            seat_layout="ZIGZAG",
        ).allocate(self.students)

        self.assertEqual(
            [item["exam_room_seat"] for item in allocations],
            [1, 3, 4],
        )

    @patch("ml.allocator._room_ml_scores", return_value=[None])
    def test_allocator_preserves_straight_seat_order(self, _ml_score):
        allocations = ClassroomAllocator(self.rooms).allocate(self.students)

        self.assertEqual(
            [item["exam_room_seat"] for item in allocations],
            [1, 2, 3],
        )

    @patch("ml.allocator._room_ml_scores", return_value=[None])
    def test_allocator_uses_full_imported_room_capacity(self, _ml_score):
        students = [
            {
                "EnrollmentNo": f"ENR-{number}",
                "SeatNo": f"MSBTE-{number}",
                "Name": f"Student {number}",
                "Dept": "Mechanical",
            }
            for number in range(1, 32)
        ]
        rooms = [{"block": "A", "room": "101", "capacity": 31}]

        allocations = ClassroomAllocator(rooms).allocate(students)

        self.assertEqual(len(allocations), 31)
        self.assertEqual(
            max(item["exam_room_seat"] for item in allocations),
            31,
        )

    def test_allocator_rejects_an_unknown_seat_layout(self):
        with self.assertRaisesMessage(
            ValueError,
            "Choose a supported seat layout:",
        ):
            ClassroomAllocator(self.rooms, seat_layout="DIAGONAL")


class RoomModelEvaluationTests(SimpleTestCase):
    @patch("ml.room_ml.cross_val_predict")
    def test_validation_ranks_positive_room_probability(self, predict):
        rows = []
        probabilities = []
        for allocation_id in range(5):
            rows.extend([
                {
                    "allocation_id": allocation_id,
                    "student_id": allocation_id,
                    "department": "Mechanical",
                    "semester": "4",
                    "subject": "ME401",
                    "room": "101",
                    "block": "A",
                    "capacity": 30,
                    "assigned": 0,
                },
                {
                    "allocation_id": allocation_id,
                    "student_id": allocation_id,
                    "department": "Mechanical",
                    "semester": "4",
                    "subject": "ME401",
                    "room": "102",
                    "block": "A",
                    "capacity": 30,
                    "assigned": 1,
                },
            ])
            probabilities.extend([
                [0.9, 0.1],
                [0.1, 0.9],
            ])

        predict.return_value = pd.DataFrame(probabilities).to_numpy()
        result = evaluate_room_model(pd.DataFrame(rows))

        self.assertEqual(result["top_room_accuracy"], 1.0)
        self.assertEqual(result["random_baseline_accuracy"], 0.5)
        self.assertEqual(result["validation_allocations"], 5)
        self.assertEqual(result["validation_students"], 5)

    def test_synthetic_room_data_is_labeled_and_balanced_per_allocation(self):
        dataframe = build_synthetic_room_training_data()

        self.assertEqual(dataframe["student_id"].nunique(), 60)
        self.assertEqual(dataframe["allocation_id"].nunique(), 720)
        self.assertEqual(len(dataframe), 4320)
        self.assertTrue(
            dataframe.groupby("allocation_id")["assigned"].sum().eq(1).all()
        )
        self.assertEqual(set(dataframe["assigned"].unique()), {0, 1})

    def test_synthetic_online_lab_data_is_labeled_and_balanced_by_exam(self):
        dataframe = build_synthetic_online_lab_training_data()

        self.assertEqual(len(dataframe), 1280)
        self.assertEqual(dataframe["student_id"].nunique(), 40)
        self.assertEqual(dataframe["allocation_id"].nunique(), 320)
        self.assertTrue(
            dataframe.groupby("allocation_id")["assigned"].sum().eq(1).all()
        )

    @patch("ml.room_ml._load_online_lab_model")
    @patch("ml.room_ml.ONLINE_MODEL_PATH")
    def test_synthetic_model_is_not_eligible_for_live_allocation(
        self,
        model_path,
        load_model,
    ):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            existing_model = Path(directory) / "prototype.pkl"
            existing_model.touch()
            model_path.is_file.return_value = True
            model_path.stat.return_value.st_mtime_ns = 1
            load_model.return_value = {
                "model_type": "SYNTHETIC_ONLINE_LAB_PROTOTYPE",
                "training_source": "deterministic_simulated_data",
                "live_allocation_eligible": False,
                "validation": {
                    "top_room_accuracy": 1,
                    "random_baseline_accuracy": 0.25,
                },
            }

            self.assertFalse(has_trained_online_lab_model())


class DatabaseAllocationTests(TestCase):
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
        session = ExamSession.objects.create(
            session_name="Winter",
            academic_year="2026-27",
            start_date="2026-10-01",
            end_date="2026-12-31",
        )
        self.timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=self.subject,
            exam_date="2026-11-01",
            start_time="09:00",
            end_time="12:00",
            reporting_time="08:30",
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
        self.students = [
            Student.objects.create(
                enrollment_number=f"ENR-{number}",
                seat_number=f"MSBTE-{number}",
                first_name=f"Student {number}",
                department=self.department,
                semester=self.semester,
            )
            for number in range(1, 4)
        ]
        for student in self.students:
            student.appearing_subjects.add(self.subject)

    def allocations(self, seat_numbers):
        return [
            {
                "enrollment_no": student.enrollment_number,
                "official_seat_no": student.seat_number,
                "department": self.department.department_name,
                "block": "A",
                "room": "101",
                "exam_room_seat": seat_number,
            }
            for student, seat_number in zip(self.students, seat_numbers)
        ]

    @patch("ml.database_saver.has_trained_room_model", return_value=False)
    def test_saver_persists_seat_layout_and_official_seat_snapshot(
        self,
        _has_model,
    ):
        run = save_allocations_to_database(
            allocations=self.allocations([1, 3, 4]),
            timetable_entry=self.timetable_entry,
            run_name="ME401 allocation",
            seat_layout="ZIGZAG",
        )

        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.seat_layout, "ZIGZAG")
        self.assertEqual(
            run.algorithm,
            "Constraint-Based Allocation (no trained ML model)",
        )
        self.assertEqual(
            list(
                run.seat_allocations.order_by("created_at", "pk")
                .values_list("official_seat_number", flat=True)
            ),
            ["MSBTE-1", "MSBTE-2", "MSBTE-3"],
        )

    def test_saver_rejects_allocations_outside_selected_seat_order(self):
        with self.assertRaisesMessage(
            ValueError,
            "do not follow the ZIGZAG seating order.",
        ):
            save_allocations_to_database(
                allocations=self.allocations([1, 2, 3]),
                timetable_entry=self.timetable_entry,
                run_name="ME401 allocation",
                seat_layout="ZIGZAG",
            )

        self.assertFalse(AllocationRun.objects.exists())

    def test_saver_rejects_department_mismatch_with_database(self):
        allocations = self.allocations([1, 3, 4])
        allocations[0]["department"] = "Civil"

        with self.assertRaisesMessage(
            ValueError,
            "Department mismatch for ENR-1",
        ):
            save_allocations_to_database(
                allocations=allocations,
                timetable_entry=self.timetable_entry,
                run_name="ME401 allocation",
                seat_layout="ZIGZAG",
            )

        self.assertFalse(AllocationRun.objects.exists())

    def test_timetable_reporting_time_is_optional_and_persisted(self):
        self.timetable_entry.refresh_from_db()
        self.assertEqual(
            self.timetable_entry.reporting_time.isoformat(),
            "08:30:00",
        )

    def test_database_allocation_uses_subject_department_and_layout(self):
        other_department = Department.objects.create(
            department_code="CE",
            department_name="Civil",
        )
        Student.objects.create(
            enrollment_number="OTHER-1",
            seat_number="OTHER-SEAT-1",
            first_name="Other",
            department=other_department,
            semester=self.semester,
        )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 allocation",
            seat_layout="ZIGZAG",
        )

        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.seat_layout, "ZIGZAG")
        self.assertIsNotNone(run.completed_at)
        self.assertEqual(run.seat_allocations.count(), 3)
        self.assertEqual(
            list(
                run.seat_allocations.order_by("created_at", "pk")
                .values_list("seat_number", flat=True)
            ),
            ["101-1", "101-3", "101-4"],
        )

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_allocation_only_includes_students_appearing_for_subject(
        self,
        _has_model,
    ):
        other_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Other Paper",
            department=self.department,
            semester=self.semester,
        )
        self.students[0].appearing_subjects.add(self.subject)
        self.students[1].appearing_subjects.clear()
        self.students[1].appearing_subjects.add(other_subject)

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 appearing students",
        )

        self.assertEqual(
            set(run.seat_allocations.values_list("student_id", flat=True)),
            {self.students[0].pk, self.students[2].pk},
        )

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_allocation_includes_students_without_appearing_subjects(
        self,
        _has_model,
    ):
        self.students[0].appearing_subjects.clear()

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 mapped students",
        )

        self.assertEqual(
            set(run.seat_allocations.values_list("student_id", flat=True)),
            {student.pk for student in self.students},
        )

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_allocation_includes_advanced_students_with_subject_backlog(
        self,
        _has_model,
    ):
        next_semester = Semester.objects.create(
            semester_number=5,
            academic_year="2026-27",
        )
        backlog_student = self.students[0]
        backlog_student.semester = next_semester
        backlog_student.save(update_fields=["semester"])
        backlog_student.appearing_subjects.clear()
        backlog_student.backlog_subjects.add(self.subject)

        unrelated_student = Student.objects.create(
            enrollment_number="ENR-NEXT-SEM",
            seat_number="MSBTE-NEXT-SEM",
            first_name="Unrelated Student",
            department=self.department,
            semester=next_semester,
        )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 backlog students",
        )

        allocated_student_ids = set(
            run.seat_allocations.values_list("student_id", flat=True)
        )
        self.assertIn(backlog_student.pk, allocated_student_ids)
        self.assertNotIn(unrelated_student.pk, allocated_student_ids)
        self.assertEqual(len(allocated_student_ids), 3)

    def test_written_allocation_uses_imported_room_capacity(self):
        self.room.capacity = 45
        self.room.save(update_fields=["capacity"])
        ExamRoomAllocation.objects.create(
            timetable_entry=self.timetable_entry,
            room=self.room,
            student_count=2,
        )
        for number in range(4, 32):
            student = Student.objects.create(
                enrollment_number=f"ENR-{number}",
                seat_number=f"MSBTE-{number}",
                first_name=f"Student {number}",
                department=self.department,
                semester=self.semester,
            )
            student.appearing_subjects.add(self.subject)

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 imported capacity",
        )

        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.seat_allocations.count(), 31)
        self.assertEqual(
            set(
                run.seat_allocations.values_list(
                    "room_id",
                    flat=True,
                )
            ),
            {self.room.pk},
        )

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_written_allocation_uses_only_rooms_needed_for_capacity(
        self,
        _has_model,
    ):
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            capacity=4,
        )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 automatic rooms",
        )

        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.seat_allocations.count(), len(self.students))
        self.assertEqual(
            set(run.seat_allocations.values_list("room_id", flat=True)),
            {self.room.pk},
        )

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_historical_completed_runs_do_not_block_latest_room_or_seat(
        self,
        _has_model,
    ):
        other_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Other Paper",
            department=self.department,
            semester=self.semester,
        )
        other_entry = ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=other_subject,
            exam_date=self.timetable_entry.exam_date,
            start_time=self.timetable_entry.start_time,
            end_time=self.timetable_entry.end_time,
        )
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            capacity=4,
        )
        for student in self.students:
            student.appearing_subjects.add(other_subject)

        old_run = AllocationRun.objects.create(
            name="Historical room assignment",
            timetable_entry=other_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=old_run,
            student=self.students[0],
            room=self.room,
            seat_number="101-1",
        )
        latest_run = AllocationRun.objects.create(
            name="Current room assignment",
            timetable_entry=other_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=latest_run,
            student=self.students[0],
            room=second_room,
            seat_number="102-1",
        )

        available_rooms = AllocationService.get_available_rooms(
            self.timetable_entry
        )
        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Current exam allocation",
        )

        self.assertIn(self.room, available_rooms)
        first_student_seat = run.seat_allocations.get(
            student=self.students[0]
        )
        self.assertEqual(first_student_seat.room, self.room)
        self.assertEqual(first_student_seat.seat_number, "101-1")

    def test_generate_session_creates_a_run_for_every_timetable_exam(self):
        second_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Thermodynamics",
            department=self.department,
            semester=self.semester,
        )
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=4,
            computer_count=4,
            internet_available=True,
        )
        online_exam = ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=second_subject,
            exam_date=self.timetable_entry.exam_date,
            start_time="09:00",
            end_time="12:00",
            exam_mode="ONLINE",
            reliever_required=False,
        )
        for student in self.students:
            student.appearing_subjects.add(second_subject)
        earlier_session = ExamSession.objects.create(
            session_name="Summer",
            academic_year="2025-26",
            start_date="2025-04-01",
            end_date="2025-06-30",
        )
        ExamTimetableEntry.objects.create(
            exam_session=earlier_session,
            subject=self.subject,
            exam_date="2025-05-01",
            start_time="09:00",
            end_time="12:00",
        )
        user = User.objects.create_user(
            username="session-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {
                "seat_layout": "ZIGZAG",
            },
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(request)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["total_exams"], 3)
        self.assertEqual(response.data["written_exams"], 2)
        self.assertEqual(response.data["online_exams"], 1)
        self.assertEqual(response.data["generated_runs"], 3)
        self.assertEqual(len(response.data["sessions"]), 2)
        self.assertEqual(
            {
                (run["session_name"], run["academic_year"])
                for run in response.data["runs"]
            },
            {("Winter", "2026-27"), ("Summer", "2025-26")},
        )
        self.assertEqual(AllocationRun.objects.count(), 3)
        self.assertTrue(
            AllocationRun.objects.get(
                timetable_entry=online_exam
            ).name == "ME402 - 102"
        )
        self.assertEqual(
            set(
                AllocationRun.objects.get(
                    timetable_entry=online_exam
                ).seat_allocations.values_list("room_id", flat=True)
            ),
            {second_room.pk},
        )
        self.assertEqual(
            set(
                AllocationRun.objects.values_list(
                    "timetable_entry__subject__subject_code",
                    flat=True,
                )
            ),
            {"ME401", "ME402"},
        )

        retry_request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {"seat_layout": "ZIGZAG"},
            format="json",
        )
        force_authenticate(retry_request, user=user)
        retry_response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(retry_request)

        self.assertEqual(retry_response.status_code, 200)
        self.assertEqual(retry_response.data["generated_runs"], 0)
        self.assertEqual(retry_response.data["skipped_runs"], 3)
        self.assertEqual(AllocationRun.objects.count(), 3)

    @patch("allocation.services.has_trained_room_model", return_value=False)
    def test_generate_session_refreshes_allocation_when_roster_changes(
        self,
        _has_model,
    ):
        existing_run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Existing allocation",
        )
        new_student = Student.objects.create(
            enrollment_number="ENR-4",
            seat_number="MSBTE-4",
            first_name="New Student",
            department=self.department,
            semester=self.semester,
        )
        new_student.appearing_subjects.add(self.subject)
        user = User.objects.create_user(
            username="refresh-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {},
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(request)

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data["generated_runs"], 1)
        self.assertEqual(response.data["skipped_runs"], 0)
        self.assertEqual(
            response.data["stale_allocations"],
            [
                {
                    "subject_code": self.subject.subject_code,
                    "exam_date": str(self.timetable_entry.exam_date),
                    "status": "refreshed",
                    "issues": ["eligible student roster changed"],
                }
            ],
        )
        latest_run = (
            AllocationRun.objects.filter(
                timetable_entry=self.timetable_entry,
                status="COMPLETED",
            )
            .order_by("-created_at", "-pk")
            .first()
        )
        self.assertNotEqual(latest_run.pk, existing_run.pk)
        self.assertEqual(
            set(latest_run.seat_allocations.values_list("student_id", flat=True)),
            {student.pk for student in [*self.students, new_student]},
        )

    def test_generate_session_supersedes_runs_when_no_students_remain(self):
        existing_run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Existing allocation",
        )
        Student.objects.filter(pk__in=[student.pk for student in self.students]).update(
            is_active=False
        )
        user = User.objects.create_user(
            username="empty-roster-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {},
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["generated_runs"], 0)
        self.assertEqual(
            AllocationRun.objects.filter(status="COMPLETED").count(),
            0,
        )
        existing_run.refresh_from_db()
        self.assertEqual(existing_run.status, "SUPERSEDED")
        self.assertEqual(existing_run.seat_allocations.count(), len(self.students))

    def test_overlapping_exam_uses_a_different_classroom(self):
        other_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Thermodynamics",
            department=self.department,
            semester=self.semester,
        )
        for student in self.students:
            student.appearing_subjects.add(other_subject)
        overlapping_exam = ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=other_subject,
            exam_date=self.timetable_entry.exam_date,
            start_time="10:00",
            end_time="13:00",
        )
        self.room.capacity = 4
        self.room.save(update_fields=["capacity"])
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            capacity=4,
            is_active=False,
        )

        AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 first exam",
        )
        second_room.is_active = True
        second_room.save(update_fields=["is_active"])

        overlapping_run = AllocationService.create_allocation_run(
            timetable_entry_id=overlapping_exam.pk,
            name="ME402 overlapping exam",
        )

        self.assertEqual(
            set(overlapping_run.seat_allocations.values_list("room_id", flat=True)),
            {second_room.pk},
        )

    def test_same_student_gets_different_bench_for_separate_exam_sessions(self):
        other_subject = Subject.objects.create(
            subject_code="ME402",
            subject_name="Thermodynamics",
            department=self.department,
            semester=self.semester,
        )
        for student in self.students:
            student.appearing_subjects.add(other_subject)
        second_exam = ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=other_subject,
            exam_date=self.timetable_entry.exam_date,
            start_time="13:00",
            end_time="16:00",
        )

        first_run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Morning allocation",
        )
        second_run = AllocationService.create_allocation_run(
            timetable_entry_id=second_exam.pk,
            name="Afternoon allocation",
        )

        first_seats = {
            allocation.student_id: allocation.seat_number
            for allocation in first_run.seat_allocations.all()
        }
        second_seats = {
            allocation.student_id: allocation.seat_number
            for allocation in second_run.seat_allocations.all()
        }
        for student_id in first_seats:
            self.assertNotEqual(first_seats[student_id], second_seats[student_id])

    def test_single_exam_can_be_reallocated_to_a_new_run(self):
        AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Existing allocation",
        )
        user = User.objects.create_user(
            username="duplicate-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate/",
            {
                "timetable_entry": self.timetable_entry.pk,
                "name": "Duplicate allocation",
            },
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate"}
        )(request)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(AllocationRun.objects.count(), 2)

    def test_single_exam_cannot_be_reallocated_after_duties_are_reported(self):
        AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Existing allocation",
        )
        faculty = Faculty.objects.create(
            employee_id="DUTY-REPORTED-1",
            first_name="Reported",
            last_name="Supervisor",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
            status="REPORTED",
        )
        user = User.objects.create_user(
            username="reported-duty-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate/",
            {
                "timetable_entry": self.timetable_entry.pk,
                "name": "Blocked duplicate allocation",
            },
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate"}
        )(request)

        self.assertEqual(response.status_code, 409)
        self.assertIn("duties", response.data["error"])
        self.assertEqual(AllocationRun.objects.count(), 1)

    def test_single_exam_cannot_be_reallocated_with_active_assigned_duties(self):
        AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="Existing allocation",
        )
        faculty = Faculty.objects.create(
            employee_id="DUTY-ASSIGNED-1",
            first_name="Assigned",
            last_name="Supervisor",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
            status="ASSIGNED",
        )
        user = User.objects.create_user(
            username="assigned-duty-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate/",
            {
                "timetable_entry": self.timetable_entry.pk,
                "name": "Blocked duplicate allocation",
            },
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate"}
        )(request)

        self.assertEqual(response.status_code, 409)
        self.assertIn("duties", response.data["error"])
        self.assertEqual(AllocationRun.objects.count(), 1)

    def test_generate_session_rolls_back_all_runs_when_an_exam_fails(self):
        other_department = Department.objects.create(
            department_code="CE",
            department_name="Civil",
        )
        other_subject = Subject.objects.create(
            subject_code="CE401",
            subject_name="Civil Engineering",
            department=other_department,
            semester=self.semester,
        )
        ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=other_subject,
            exam_date="2026-11-02",
            start_time="09:00",
            end_time="12:00",
        )
        for number in range(1, 6):
            student = Student.objects.create(
                enrollment_number=f"CIVIL-{number}",
                first_name=f"Civil Student {number}",
                department=other_department,
                semester=self.semester,
            )
            student.appearing_subjects.add(other_subject)
        user = User.objects.create_user(
            username="session-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {},
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(request)

        self.assertEqual(response.status_code, 400)
        self.assertIn("CE401", response.data["error"])
        self.assertEqual(AllocationRun.objects.count(), 0)
        self.assertEqual(StudentSeatAllocation.objects.count(), 0)

    def test_generate_session_skips_exams_without_matching_active_students(self):
        other_department = Department.objects.create(
            department_code="CE",
            department_name="Civil",
        )
        other_subject = Subject.objects.create(
            subject_code="CE401",
            subject_name="Civil Engineering",
            department=other_department,
            semester=self.semester,
        )
        ExamTimetableEntry.objects.create(
            exam_session=self.timetable_entry.exam_session,
            subject=other_subject,
            exam_date="2026-11-02",
            start_time="09:00",
            end_time="12:00",
        )
        user = User.objects.create_user(
            username="session-allocation-coordinator",
            is_staff=True,
        )
        request = APIRequestFactory().post(
            "/api/allocation/runs/generate-session/",
            {},
            format="json",
        )
        force_authenticate(request, user=user)

        response = AllocationRunViewSet.as_view(
            {"post": "generate_session"}
        )(request)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["generated_runs"], 1)
        self.assertEqual(
            response.data["skipped_no_students"],
            [
                {
                    "subject_code": "CE401",
                    "exam_date": "2026-11-02",
                    "reason": (
                        "No active students match this exam's department, "
                        "semester, and appearing subject."
                    ),
                }
            ],
        )
        self.assertEqual(AllocationRun.objects.count(), 1)
        self.assertEqual(
            AllocationRun.objects.get().timetable_entry,
            self.timetable_entry,
        )

    def test_completed_allocation_run_exports_student_seats_and_locations(self):
        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 allocation export",
        )
        faculty = Faculty.objects.create(
            employee_id="FAC-101",
            first_name="Duty",
            last_name="Supervisor",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.room,
            status="ASSIGNED",
        )
        reliever = Faculty.objects.create(
            employee_id="FAC-102",
            first_name="Duty",
            last_name="Reliever",
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=reliever,
            duty_type="RELIEVER",
            status="ASSIGNED",
        )
        user = User.objects.create_user(
            username="allocation-export-admin",
            is_staff=True,
        )
        request = APIRequestFactory().get(
            f"/api/allocation/runs/{run.pk}/export/"
        )
        force_authenticate(request, user=user)
        response = AllocationRunViewSet.as_view(
            {"get": "export"}
        )(request, pk=run.pk)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Disposition"],
            f'attachment; filename="allocation_ME401_run_{run.pk}.xlsx"',
        )
        workbook = openpyxl.load_workbook(
            BytesIO(response.content),
            read_only=True,
        )
        self.assertEqual(
            workbook.sheetnames,
            ["Student Seats", "Faculty Duties", "Location Summary"],
        )
        seats = list(workbook["Student Seats"].values)
        self.assertIn("Enrollment Number", seats[8])
        self.assertEqual(len(seats) - 9, 3)
        self.assertEqual(
            list(workbook["Location Summary"].values)[2][3],
            "101",
        )
        faculty_rows = list(workbook["Faculty Duties"].values)
        self.assertIn("Employee ID", faculty_rows[7])
        supervisor_row = next(row for row in faculty_rows[8:] if row[2] == "FAC-101")
        reliever_row = next(row for row in faculty_rows[8:] if row[2] == "FAC-102")
        self.assertEqual(supervisor_row[9], "101")
        self.assertEqual(reliever_row[9], "Roaming - all allocated rooms")

    def test_incomplete_allocation_run_cannot_be_exported(self):
        run = AllocationRun.objects.create(
            name="ME401 pending export",
            timetable_entry=self.timetable_entry,
            status="RUNNING",
        )
        user = User.objects.create_user(
            username="allocation-export-admin",
            is_staff=True,
        )
        request = APIRequestFactory().get(
            f"/api/allocation/runs/{run.pk}/export/"
        )
        force_authenticate(request, user=user)
        response = AllocationRunViewSet.as_view(
            {"get": "export"}
        )(request, pk=run.pk)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.data["detail"],
            "Only completed allocation runs can be exported.",
        )

    @patch("allocation.services.has_trained_room_model", return_value=True)
    @patch(
        "allocation.services.predict_room_scores",
        return_value=[0.1, 0.9],
    )
    def test_database_allocation_uses_validated_ml_room_scores(
        self,
        predict_scores,
        _has_model,
    ):
        second_room = Room.objects.create(
            floor=self.room.floor,
            room_number="102",
            capacity=4,
        )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 ML allocation",
        )

        self.assertEqual(
            run.algorithm,
            "ML + Constraint-Based Allocation",
        )
        self.assertEqual(
            list(
                run.seat_allocations.order_by("created_at", "pk")
                .values_list("room_id", "seat_number")
            ),
            [
                (second_room.pk, "102-1"),
                (second_room.pk, "102-2"),
                (second_room.pk, "102-3"),
            ],
        )
        self.assertEqual(
            run.seat_allocations.filter(room=second_room).count(),
            3,
        )
        self.assertEqual(
            run.seat_allocations.filter(room=self.room).count(),
            0,
        )
        self.assertEqual(predict_scores.call_count, 1)

    def test_failed_database_allocation_is_recorded_as_failed(self):
        self.room.capacity = 1
        self.room.save()

        with self.assertRaisesMessage(ValueError, "capacity is not enough"):
            AllocationService.create_allocation_run(
                timetable_entry_id=self.timetable_entry.pk,
                name="ME401 allocation",
            )

        run = AllocationRun.objects.get(name="ME401 allocation")
        self.assertEqual(run.status, "FAILED")
        self.assertEqual(run.seat_allocations.count(), 0)

    def test_online_exam_automatically_uses_all_eligible_labs(self):
        self.timetable_entry.exam_mode = "ONLINE"
        self.timetable_entry.reliever_required = False
        self.timetable_entry.save()
        self.room.location_type = "LAB"
        self.room.exam_mode = "ONLINE"
        self.room.computer_count = 2
        self.room.internet_available = True
        self.room.capacity = 4
        self.room.save()
        second_lab = Room.objects.create(
            floor=self.room.floor,
            room_number="LAB-102",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=3,
            computer_count=2,
            internet_available=True,
        )
        ExamRoomAllocation.objects.create(
            timetable_entry=self.timetable_entry,
            room=self.room,
            student_count=1,
        )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 online bootstrap",
        )

        self.assertEqual(
            run.algorithm,
            "Online Lab Capacity-Constrained Allocation",
        )
        self.assertEqual(run.status, "COMPLETED")
        self.assertEqual(run.seat_allocations.count(), len(self.students))
        self.assertEqual(
            set(run.seat_allocations.values_list("room_id", flat=True)),
            {self.room.pk, second_lab.pk},
        )
        self.assertLessEqual(
            run.seat_allocations.filter(room=self.room).count(),
            2,
        )
        self.assertLessEqual(
            run.seat_allocations.filter(room=second_lab).count(),
            2,
        )

    @patch("allocation.services.has_trained_room_model", return_value=True)
    @patch(
        "allocation.services.predict_room_scores",
    )
    def test_online_exam_uses_capacity_balancing_even_if_written_model_exists(
        self, predict_scores, _has_model
    ):
        self.timetable_entry.exam_mode = "ONLINE"
        self.timetable_entry.reliever_required = True
        self.timetable_entry.save()
        self.room.location_type = "LAB"
        self.room.exam_mode = "ONLINE"
        self.room.computer_count = 4
        self.room.internet_available = True
        self.room.capacity = 4
        self.room.save()
        second_lab = Room.objects.create(
            floor=self.room.floor,
            room_number="LAB-102",
            room_name="Computer Lab 102",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=4,
            computer_count=4,
            internet_available=True,
        )
        for lab in (self.room, second_lab):
            ExamRoomAllocation.objects.create(
                timetable_entry=self.timetable_entry,
                room=lab,
                student_count=1,
            )

        run = AllocationService.create_allocation_run(
            timetable_entry_id=self.timetable_entry.pk,
            name="ME401 online ML",
        )

        self.assertEqual(
            run.algorithm,
            "Online Lab Capacity-Constrained Allocation",
        )
        self.assertEqual(run.status, "COMPLETED")
        predict_scores.assert_not_called()
        self.assertEqual(
            set(run.seat_allocations.values_list("room_id", flat=True)),
            {self.room.pk},
        )
        self.assertEqual(run.seat_allocations.count(), 3)
        self.assertLessEqual(
            run.seat_allocations.filter(room=second_lab).count(),
            second_lab.computer_count,
        )

    def test_online_training_data_uses_pc_capacity_not_manual_exam_limit(self):
        self.timetable_entry.exam_mode = "ONLINE"
        self.timetable_entry.reliever_required = False
        self.timetable_entry.save()
        self.room.location_type = "LAB"
        self.room.exam_mode = "ONLINE"
        self.room.computer_count = 2
        self.room.internet_available = True
        self.room.capacity = 4
        self.room.save()
        second_lab = Room.objects.create(
            floor=self.room.floor,
            room_number="LAB-102",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=5,
            computer_count=4,
            internet_available=True,
        )
        for lab in (self.room, second_lab):
            ExamRoomAllocation.objects.create(
                timetable_entry=self.timetable_entry,
                room=lab,
                student_count=1,
            )
        run = AllocationRun.objects.create(
            name="ME401 online history",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        students = list(self.students)
        for number in range(4, 21):
            students.append(Student.objects.create(
                enrollment_number=f"ENR-{number}",
                seat_number=f"MSBTE-{number}",
                first_name=f"Student {number}",
                department=self.department,
                semester=self.semester,
            ))

        for index, student in enumerate(students):
            lab = (self.room, second_lab)[index % 2]
            StudentSeatAllocation.objects.create(
                allocation_run=run,
                student=student,
                room=lab,
                seat_number=f"{lab.room_number}-{index // 2 + 1}",
            )

        training_data = build_online_lab_training_data()

        capacities = training_data.groupby("room")["capacity"].first()
        self.assertEqual(capacities[self.room.room_number], 2)
        self.assertEqual(capacities[second_lab.room_number], 4)


class OnlineLabAllocationVisibilityTests(TestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.department = Department.objects.create(
            department_code="VIS",
            department_name="Visual Computing",
        )
        self.semester = Semester.objects.create(
            semester_number=2,
            academic_year="2026-27",
        )
        self.subject = Subject.objects.create(
            subject_code="VIS201",
            subject_name="Computer Systems",
            department=self.department,
            semester=self.semester,
        )
        session = ExamSession.objects.create(
            session_name="Online",
            academic_year="2026-27",
            start_date="2026-10-01",
            end_date="2026-12-31",
        )
        self.exam = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=self.subject,
            exam_date="2026-11-01",
            start_time="09:00",
            end_time="12:00",
            exam_mode="ONLINE",
            reliever_required=False,
        )
        campus = Campus.objects.create(campus_name="Visibility Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="Lab Block",
            block_code="LB",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        self.lab = Room.objects.create(
            floor=floor,
            room_number="LAB-1",
            room_name="Online Lab 1",
            location_type="LAB",
            exam_mode="ONLINE",
            capacity=20,
            computer_count=20,
            internet_available=True,
        )
        self.run = AllocationRun.objects.create(
            name="VIS201 online",
            timetable_entry=self.exam,
            status="COMPLETED",
        )
        ExamRoomAllocation.objects.create(
            timetable_entry=self.exam,
            room=self.lab,
            student_count=2,
        )
        self.students = [
            Student.objects.create(
                enrollment_number=f"VIS-{number}",
                first_name=f"Student {number}",
                department=self.department,
                semester=self.semester,
            )
            for number in (1, 2)
        ]
        for index, student in enumerate(self.students, start=1):
            StudentSeatAllocation.objects.create(
                allocation_run=self.run,
                student=student,
                room=self.lab,
                seat_number=f"LAB-1-{index}",
            )

    def list_allocations_as(self, user):
        request = self.factory.get("/api/allocation/student-seats/")
        force_authenticate(request, user=user)
        return StudentSeatAllocationViewSet.as_view({"get": "list"})(request)

    def test_completed_seat_api_returns_only_latest_run(self):
        latest_run = AllocationRun.objects.create(
            name="Latest VIS201 allocation",
            timetable_entry=self.exam,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=latest_run,
            student=self.students[0],
            room=self.lab,
            seat_number="LAB-1-3",
        )
        user = User.objects.create_user(username="visibility-admin")
        UserProfile.objects.create(user=user, role=UserProfile.Role.ADMIN)

        response = self.list_allocations_as(user)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["allocation_run"], latest_run.pk)

    def test_student_only_sees_their_own_online_lab_assignment(self):
        user = User.objects.create_user(username="VIS-1", password="student")
        UserProfile.objects.create(user=user, role=UserProfile.Role.STUDENT)
        StudentRegistrationOTP.objects.create(
            enrollment_number="VIS-1",
            username="VIS-1",
            mobile="",
            otp="verified",
            expires_at=timezone.now() + timedelta(minutes=10),
            is_verified=True,
        )

        response = self.list_allocations_as(user)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["enrollment_number"], "VIS-1")
        self.assertEqual(response.data[0]["exam_mode"], "ONLINE")
        self.assertEqual(response.data[0]["room_name"], "Online Lab 1")
        self.assertEqual(response.data[0]["allocation_status"], "COMPLETED")
        self.assertEqual(response.data[0]["exam_subject_code"], "VIS201")
        self.assertEqual(response.data[0]["session_name"], "Online")
        self.assertEqual(response.data[0]["exam_date"], "2026-11-01")
        self.assertEqual(response.data[0]["exam_start_time"], "09:00:00")
        self.assertEqual(response.data[0]["exam_student_limit"], 20)

    def test_student_cannot_request_another_students_allocation_by_id(self):
        user = User.objects.create_user(username="VIS-1")
        UserProfile.objects.create(user=user, role=UserProfile.Role.STUDENT)
        StudentRegistrationOTP.objects.create(
            enrollment_number="VIS-1",
            username="VIS-1",
            mobile="",
            otp="verified",
            expires_at=timezone.now() + timedelta(minutes=10),
            is_verified=True,
        )
        request = self.factory.get(
            "/api/allocation/student-seats/",
            {"student": self.students[1].pk},
        )
        force_authenticate(request, user=user)

        response = StudentSeatAllocationViewSet.as_view(
            {"get": "list"}
        )(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, [])

    def test_student_without_registration_link_is_matched_by_unique_college_contact(self):
        student = self.students[0]
        student.email = "student@example.test"
        student.mobile = "9876543210"
        student.save(update_fields=["email", "mobile"])
        user = User.objects.create_user(
            username="student",
            email=student.email,
        )
        UserProfile.objects.create(
            user=user,
            role=UserProfile.Role.STUDENT,
            mobile=student.mobile,
        )

        response = self.list_allocations_as(user)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["enrollment_number"], "VIS-1")

    def test_student_cannot_modify_seat_allocations(self):
        user = User.objects.create_user(username="VIS-1")
        UserProfile.objects.create(user=user, role=UserProfile.Role.STUDENT)
        request = self.factory.post(
            "/api/allocation/student-seats/",
            {},
            format="json",
        )
        force_authenticate(request, user=user)

        response = StudentSeatAllocationViewSet.as_view(
            {"get": "list"}
        )(request)

        self.assertEqual(response.status_code, 405)

    def test_inactive_management_profile_cannot_read_all_seat_allocations(self):
        user = User.objects.create_user(username="inactive-seat-admin")
        UserProfile.objects.create(
            user=user,
            role=UserProfile.Role.ADMIN,
            is_active=False,
        )

        response = self.list_allocations_as(user)

        self.assertEqual(response.status_code, 403)

    def test_pending_run_seats_are_not_returned_as_assignments(self):
        pending_run = AllocationRun.objects.create(
            name="Pending VIS201 online",
            timetable_entry=self.exam,
            status="PENDING",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=pending_run,
            student=self.students[0],
            room=self.lab,
            seat_number="LAB-1-PENDING",
        )
        admin = User.objects.create_user(username="seat-admin")
        UserProfile.objects.create(user=admin, role=UserProfile.Role.ADMIN)

        response = self.list_allocations_as(admin)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)
        self.assertTrue(
            all(item["allocation_status"] == "COMPLETED" for item in response.data)
        )

    def test_director_can_view_all_completed_seat_allocations(self):
        director = User.objects.create_user(username="seat-director")
        UserProfile.objects.create(
            user=director,
            role=UserProfile.Role.DIRECTOR,
        )

        response = self.list_allocations_as(director)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)

    def test_faculty_only_sees_students_in_their_assigned_online_lab(self):
        user = User.objects.create_user(username="lab-faculty", password="faculty")
        UserProfile.objects.create(user=user, role=UserProfile.Role.FACULTY)
        faculty = Faculty.objects.create(
            employee_id="LAB-FAC-1",
            first_name="Lab",
            last_name="Faculty",
            user=user,
            department=self.department,
        )
        DutyAssignment.objects.create(
            timetable_entry=self.exam,
            faculty=faculty,
            duty_type="SUPERVISOR",
            room=self.lab,
        )

        response = self.list_allocations_as(user)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 2)
        self.assertTrue(
            all(item["room_name"] == "Online Lab 1" for item in response.data)
        )
