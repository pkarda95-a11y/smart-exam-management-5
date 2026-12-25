from datetime import date, time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from rest_framework.test import APIClient

from accounts.models import UserProfile
from allocation.models import AllocationRun, StudentSeatAllocation
from duty_management.models import (
    DutyAssignment,
    FacultyAvailability,
    FacultyDutyFeedback,
    ReplacementRequest,
)
from duty_management.ml.faculty_duty_ml import FacultyDutyML
from duty_management.ml.training_data import (
    FACULTY_FEATURE_COLUMNS,
    build_feedback_training_dataset,
)
from duty_management.ml.train_faculty_model import train_model
from duty_management.services.duty_generator import DutyGenerator
from duty_management.services.rule_engine import DutyRuleEngine
from duty_management.services.duty_optimizer import DutyOptimizer
from examinations.models import ExamSession, ExamTimetableEntry
from faculty.models import Faculty
from faculty.models import Subject
from locations.models import Block, Campus, Floor, Room
from students.models import Department, Semester, Student


User = get_user_model()


class OnlineExamRelieverTests(TestCase):
    def test_reliever_count_rounds_up_for_each_group_of_five_supervisors(self):
        self.assertEqual(DutyOptimizer.get_reliever_count(0), 0)
        self.assertEqual(DutyOptimizer.get_reliever_count(1), 1)
        self.assertEqual(DutyOptimizer.get_reliever_count(4), 1)
        self.assertEqual(DutyOptimizer.get_reliever_count(5), 1)
        self.assertEqual(DutyOptimizer.get_reliever_count(6), 2)
        self.assertEqual(DutyOptimizer.get_reliever_count(9), 2)
        self.assertEqual(DutyOptimizer.get_reliever_count(10), 2)
        self.assertEqual(DutyOptimizer.get_reliever_count(36), 8)
        self.assertEqual(DutyOptimizer.get_reliever_count(39), 8)

    def test_online_exam_with_no_reliever_requirement_skips_reliever_duties(self):
        optimizer = DutyOptimizer(
            timetable_entry=SimpleNamespace(
                exam_mode="ONLINE",
                reliever_required=False,
            ),
            rooms=[],
            rule_engine=None,
        )

        self.assertEqual(optimizer.allocate_relievers([]), [])

    def test_online_exam_requires_coordinator_reliever_decision(self):
        optimizer = DutyOptimizer(
            timetable_entry=SimpleNamespace(
                exam_mode="ONLINE",
                reliever_required=None,
            ),
            rooms=[],
            rule_engine=None,
        )

        with self.assertRaisesMessage(
            ValueError,
            "must choose whether an online exam needs a reliever",
        ):
            optimizer.allocate_relievers([])


class DutyGeneratorRoomTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="DUTY",
            department_name="Duty Test Department",
        )
        self.semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        self.subject = Subject.objects.create(
            subject_code="DUTY-101",
            subject_name="Duty Test",
            department=self.department,
            semester=self.semester,
        )
        self.session = ExamSession.objects.create(
            session_name="Duty Test",
            academic_year="2099-00",
            start_date=date(2099, 10, 22),
            end_date=date(2099, 10, 22),
        )
        self.timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date=date(2099, 10, 22),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        campus = Campus.objects.create(campus_name="Duty Test Campus")
        block = Block.objects.create(
            campus=campus,
            block_name="A",
            block_code="A",
        )
        floor = Floor.objects.create(block=block, floor_number=1)
        self.room = Room.objects.create(
            floor=floor,
            room_number="101",
            capacity=30,
        )

    def test_duty_generator_uses_rooms_from_completed_student_allocation(self):
        student = Student.objects.create(
            enrollment_number="DUTY-0001",
            first_name="Test",
            department=self.department,
            semester=self.semester,
        )
        run = AllocationRun.objects.create(
            name="Completed allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=student,
            room=self.room,
            seat_number="101-1",
        )

        rooms = DutyGenerator(self.timetable_entry)._get_rooms()

        self.assertEqual(rooms, [self.room])

    def test_reconcile_cancels_duplicate_and_stale_supervisor_assignments(self):
        student = Student.objects.create(
            enrollment_number="RECON-0001",
            first_name="Reconcile",
            department=self.department,
            semester=self.semester,
        )
        run = AllocationRun.objects.create(
            name="Reconciled allocation",
            timetable_entry=self.timetable_entry,
            status="COMPLETED",
        )
        StudentSeatAllocation.objects.create(
            allocation_run=run,
            student=student,
            room=self.room,
            seat_number="101-1",
        )

        other_floor = self.room.floor
        stale_room = Room.objects.create(
            floor=other_floor,
            room_number="102",
            capacity=30,
        )
        faculties = [
            Faculty.objects.create(
                employee_id=f"RECON-{number}",
                first_name=f"Faculty {number}",
                department=self.department,
            )
            for number in range(1, 4)
        ]
        kept = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculties[0],
            duty_type="SUPERVISOR",
            room=self.room,
            status="REPORTED",
        )
        duplicate = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculties[1],
            duty_type="SUPERVISOR",
            room=self.room,
            status="ASSIGNED",
        )
        stale = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=faculties[2],
            duty_type="SUPERVISOR",
            room=stale_room,
            status="ASSIGNED",
        )

        coordinator = User.objects.create_user(
            username="duty-reconcile-coordinator",
        )
        UserProfile.objects.create(
            user=coordinator,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        client = APIClient()
        client.force_authenticate(user=coordinator)

        response = client.post(
            reverse("coordinator-reconcile-duty-allocation"),
            {"timetable_entry_id": self.timetable_entry.pk},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            set(response.data["cancelled_assignment_ids"]),
            {duplicate.pk, stale.pk},
        )
        kept.refresh_from_db()
        duplicate.refresh_from_db()
        stale.refresh_from_db()
        self.assertEqual(kept.status, "REPORTED")
        self.assertEqual(duplicate.status, "CANCELLED")
        self.assertEqual(stale.status, "CANCELLED")
        self.assertEqual(response.data["remaining_supervisors"], 1)
        self.assertEqual(response.data["required_supervisors"], 1)

    def test_duty_generator_requires_completed_student_seat_allocation(self):
        with self.assertRaisesMessage(
            ValueError,
            "No allocated student seats were found",
        ):
            DutyGenerator(self.timetable_entry)._get_rooms()

    def test_sitting_quota_is_one_reliever_per_five_allocated_rooms(self):
        entries = [self.timetable_entry]
        for _number in range(2, 7):
            entries.append(
                ExamTimetableEntry.objects.create(
                    exam_session=self.session,
                    subject=self.subject,
                    exam_date=self.timetable_entry.exam_date,
                    start_time=self.timetable_entry.start_time,
                    end_time=self.timetable_entry.end_time,
                )
            )

        for number, entry in enumerate(entries, start=1):
            run = AllocationRun.objects.create(
                name=f"Simultaneous allocation {number}",
                timetable_entry=entry,
                status="COMPLETED",
            )
            student = Student.objects.create(
                enrollment_number=f"SITTING-{number:03d}",
                first_name=f"Sitting Student {number}",
                department=self.department,
                semester=self.semester,
            )
            StudentSeatAllocation.objects.create(
                allocation_run=run,
                student=student,
                room=self.room,
                seat_number=f"SITTING-{number:03d}",
            )

        quotas = [
            DutyGenerator(entry)._get_sitting_reliever_quota(1)
            for entry in entries
        ]

        self.assertEqual(quotas, [1, 0, 0, 0, 0, 1])
        self.assertEqual(sum(quotas), 2)

    def test_later_sitting_quota_waits_for_earlier_entry_allocation(self):
        later_entry = ExamTimetableEntry.objects.create(
            exam_session=self.session,
            subject=self.subject,
            exam_date=self.timetable_entry.exam_date,
            start_time=self.timetable_entry.start_time,
            end_time=self.timetable_entry.end_time,
        )

        with self.assertRaisesMessage(
            ValueError,
            "Complete student allocation for every earlier exam",
        ):
            DutyGenerator(later_entry)._get_sitting_reliever_quota(1)


class ExamRelieverCountTests(TestCase):
    def setUp(self):
        department = Department.objects.create(
            department_code="SESSION",
            department_name="Session Test Department",
        )
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        self.session = ExamSession.objects.create(
            session_name="Morning",
            academic_year="2099-00",
            start_date=date(2099, 10, 22),
            end_date=date(2099, 10, 30),
        )
        self.campus = Campus.objects.create(
            campus_name="Session Test Campus"
        )
        self.block = Block.objects.create(
            campus=self.campus,
            block_name="A",
            block_code="A",
        )
        self.floor = Floor.objects.create(
            block=self.block,
            floor_number=1,
        )
        for number in range(1, 6):
            subject = Subject.objects.create(
                subject_code=f"SESSION-{number:03d}",
                subject_name=f"Session Test {number}",
                department=department,
                semester=semester,
            )
            entry = ExamTimetableEntry.objects.create(
                exam_session=self.session,
                subject=subject,
                exam_date=date(2099, 10, 22 + number),
                start_time=time(9, 0),
                end_time=time(12, 0),
            )
            room = Room.objects.create(
                floor=self.floor,
                room_number=f"{number:03d}",
                capacity=30,
            )
            student = Student.objects.create(
                enrollment_number=f"SESSION-{number:03d}",
                first_name=f"Student {number}",
                department=department,
                semester=semester,
            )
            run = AllocationRun.objects.create(
                name=f"Session allocation {number}",
                timetable_entry=entry,
                status="COMPLETED",
            )
            StudentSeatAllocation.objects.create(
                allocation_run=run,
                student=student,
                room=room,
                seat_number=f"{number:03d}-1",
            )
            if number == 5:
                self.fifth_entry = entry
                self.fifth_room = room
            if number == 1:
                self.first_entry = entry
                self.first_room = room

        self.reliever = Faculty.objects.create(
            employee_id="SESSION-RELIEVER",
            first_name="Session",
            last_name="Reliever",
            department=department,
        )

    def _allocate_reliever(self, entry, room, supervisor_id    ):
        optimizer = DutyOptimizer(
            entry,
            rooms=[room],
            rule_engine=Mock(),
        )
        optimizer.rule_engine.get_valid_session_faculty.return_value = [
            self.reliever
        ]
        with patch.object(
            optimizer,
            "rank_faculty",
            return_value=[{
                "faculty": self.reliever,
                "score": 0.5,
                "features": {},
            }],
        ):
            return optimizer.allocate_relievers([
                {"faculty": SimpleNamespace(pk=supervisor_id)}
            ])

    def test_different_exam_sittings_get_separate_reliever_quotas(self):
        first = self._allocate_reliever(
            self.first_entry,
            self.first_room,
            1001,
        )
        fifth = self._allocate_reliever(
            self.fifth_entry,
            self.fifth_room,
            1005,
        )

        self.assertEqual(len(first), 1)
        self.assertEqual(len(fifth), 1)


class DutyOptimizerFairnessTests(TestCase):
    def setUp(self):
        self.department = Department.objects.create(
            department_code="FAIR",
            department_name="Fairness Test Department",
        )
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        subject = Subject.objects.create(
            subject_code="FAIR-101",
            subject_name="Fairness Test",
            department=self.department,
            semester=semester,
        )
        session = ExamSession.objects.create(
            session_name="Fairness Test",
            academic_year="2099-00",
            start_date=date(2099, 10, 22),
            end_date=date(2099, 10, 22),
        )
        self.timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=date(2099, 10, 22),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        self.faculty = [
            Faculty.objects.create(
                employee_id=f"FAIR-{index}",
                first_name=f"Faculty {index}",
                department=self.department,
            )
            for index in range(1, 4)
        ]
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty[0],
            duty_type="SUPERVISOR",
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty[0],
            duty_type="SUPERVISOR",
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty[1],
            duty_type="SUPERVISOR",
        )
        DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty[1],
            duty_type="RELIEVER",
        )

    @patch("duty_management.services.duty_optimizer.FacultyDutyML")
    def test_supervisor_selection_prioritizes_lowest_supervisor_workload(
        self,
        ml_model,
    ):
        ml_model.return_value.predict.side_effect = [
            {"score": 100},
            {"score": 80},
            {"score": 1},
        ]
        optimizer = DutyOptimizer(
            self.timetable_entry,
            rooms=[],
            rule_engine=None,
        )

        ranked = optimizer.rank_faculty(
            self.faculty,
            duty_type="SUPERVISOR",
        )

        self.assertEqual(
            [item["faculty"].pk for item in ranked],
            [self.faculty[2].pk, self.faculty[1].pk, self.faculty[0].pk],
        )

    @patch("duty_management.services.duty_optimizer.FacultyDutyML")
    def test_reliever_selection_balances_reliever_workload_separately(
        self,
        ml_model,
    ):
        ml_model.return_value.predict.side_effect = [
            {"score": 100},
            {"score": 80},
            {"score": 1},
        ]
        optimizer = DutyOptimizer(
            self.timetable_entry,
            rooms=[],
            rule_engine=None,
        )

        ranked = optimizer.rank_faculty(
            self.faculty,
            duty_type="RELIEVER",
        )

        self.assertEqual(
            [item["faculty"].pk for item in ranked],
            [self.faculty[0].pk, self.faculty[2].pk, self.faculty[1].pk],
        )


class FacultyDutyMLTests(TestCase):
    @patch("duty_management.ml.faculty_duty_ml.FacultyDutyPredictor")
    @patch.object(FacultyDutyML, "get_features")
    def test_prediction_calculates_historical_features_only_once(
        self,
        get_features,
        predictor_class,
    ):
        features = {
            "total_duties": 3,
            "supervisor_duties": 2,
            "reliever_duties": 1,
            "morning_duties": 2,
            "afternoon_duties": 1,
            "recent_duties": 1,
            "last_duty_days": 10,
            "replacement_count": 0,
            "consecutive_duties": 0,
        }
        get_features.return_value = features
        predictor = predictor_class.return_value
        predictor.predict.return_value = 80.0
        faculty = SimpleNamespace(
            id=1,
            employee_id="ML-001",
            first_name="Test",
            last_name="Faculty",
            department_id=1,
        )
        timetable_entry = SimpleNamespace(exam_date=date(2099, 10, 22))

        result = FacultyDutyML(faculty, timetable_entry).predict()

        self.assertEqual(result["score"], 80.0)
        self.assertEqual(result["features"], features)
        get_features.assert_called_once_with()
        predictor.predict.assert_called_once()

    @patch(
        "duty_management.ml.faculty_duty_ml.FacultyDutyPredictor",
        side_effect=ValueError("unverified model"),
    )
    @patch.object(FacultyDutyML, "get_features")
    def test_unverified_model_uses_neutral_score_without_blocking_duties(
        self,
        get_features,
        _predictor_class,
    ):
        get_features.return_value = {
            "total_duties": 0,
            "supervisor_duties": 0,
            "reliever_duties": 0,
            "morning_duties": 0,
            "afternoon_duties": 0,
            "recent_duties": 0,
            "last_duty_days": 999,
            "replacement_count": 0,
            "consecutive_duties": 0,
        }
        faculty = SimpleNamespace(
            id=1,
            employee_id="ML-001",
            first_name="Test",
            last_name="Faculty",
            department_id=1,
        )
        timetable_entry = SimpleNamespace(exam_date=date(2099, 10, 22))

        result = FacultyDutyML(faculty, timetable_entry).predict()

        self.assertEqual(result["score"], 0.0)
        self.assertEqual(result["features"]["total_duties"], 0)

    def test_features_exclude_same_day_and_future_duties(self):
        department = Department.objects.create(
            department_code="MLHISTORY",
            department_name="ML History Test Department",
        )
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        subject = Subject.objects.create(
            subject_code="MLHISTORY-101",
            subject_name="ML History Test",
            department=department,
            semester=semester,
        )
        session = ExamSession.objects.create(
            session_name="ML History Test",
            academic_year="2099-00",
            start_date=date(2099, 10, 21),
            end_date=date(2099, 10, 23),
        )
        past_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=date(2099, 10, 21),
            start_time=time(10, 0),
            end_time=time(13, 0),
        )
        future_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=date(2099, 10, 23),
            start_time=time(10, 0),
            end_time=time(13, 0),
        )
        target_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=date(2099, 10, 22),
            start_time=time(10, 0),
            end_time=time(13, 0),
        )
        faculty = Faculty.objects.create(
            employee_id="MLHISTORY-001",
            first_name="History",
            department=department,
        )
        other_faculty = Faculty.objects.create(
            employee_id="MLHISTORY-002",
            first_name="Other",
            department=department,
        )
        previous_assignment = DutyAssignment.objects.create(
            timetable_entry=past_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
        )
        DutyAssignment.objects.create(
            timetable_entry=future_entry,
            faculty=faculty,
            duty_type="RELIEVER",
        )
        replaced_assignment = DutyAssignment.objects.create(
            timetable_entry=past_entry,
            faculty=faculty,
            duty_type="SUPERVISOR",
            status="REPLACED",
        )
        ReplacementRequest.objects.create(
            duty_assignment=previous_assignment,
            requested_by=faculty,
            requested_to=other_faculty,
            reason="Past duty request",
        )
        ReplacementRequest.objects.create(
            duty_assignment=replaced_assignment,
            requested_by=faculty,
            requested_to=other_faculty,
            reason="Replaced duty request",
        )

        features = FacultyDutyML(
            faculty,
            target_entry,
        ).get_features()

        self.assertEqual(features["total_duties"], 1)
        self.assertEqual(features["supervisor_duties"], 1)
        self.assertEqual(features["reliever_duties"], 0)
        self.assertEqual(features["recent_duties"], 1)
        self.assertEqual(features["replacement_count"], 1)


class FacultyDutyFeedbackTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.department = Department.objects.create(
            department_code="FEEDBACK",
            department_name="Feedback Test Department",
        )
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        subject = Subject.objects.create(
            subject_code="FEEDBACK-101",
            subject_name="Feedback Test",
            department=self.department,
            semester=semester,
        )
        session = ExamSession.objects.create(
            session_name="Feedback Test",
            academic_year="2099-00",
            start_date=date(2099, 10, 22),
            end_date=date(2099, 10, 22),
        )
        self.timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=date(2099, 10, 22),
            start_time=time(9, 0),
            end_time=time(12, 0),
        )
        self.coordinator = User.objects.create_user(
            username="feedback_coordinator",
        )
        UserProfile.objects.create(
            user=self.coordinator,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )
        self.faculty_user = User.objects.create_user(
            username="feedback_faculty",
        )
        UserProfile.objects.create(
            user=self.faculty_user,
            role=UserProfile.Role.FACULTY,
        )
        self.faculty = Faculty.objects.create(
            employee_id="FEEDBACK-001",
            first_name="Feedback",
            last_name="Faculty",
            user=self.faculty_user,
            department=self.department,
        )
        self.assignment = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty,
            duty_type="SUPERVISOR",
            status="ASSIGNED",
            ml_features={
                column: 1
                for column in FACULTY_FEATURE_COLUMNS
            },
        )
        self.feedback_url = reverse("coordinator-duty-feedback")

    def test_coordinator_can_save_and_update_feedback_rating(self):
        self.client.force_authenticate(user=self.coordinator)

        first_response = self.client.post(
            self.feedback_url,
            {
                "assignment_id": self.assignment.pk,
                "rating": 4,
            },
            format="json",
        )
        second_response = self.client.post(
            self.feedback_url,
            {
                "assignment_id": self.assignment.pk,
                "rating": 5,
            },
            format="json",
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(
            FacultyDutyFeedback.objects.filter(
                assignment=self.assignment,
            ).count(),
            1,
        )
        self.assertEqual(
            FacultyDutyFeedback.objects.get(
                assignment=self.assignment,
            ).rating,
            5,
        )

    def test_feedback_requires_coordinator_role_and_integer_rating(self):
        self.client.force_authenticate(user=self.faculty_user)
        forbidden_response = self.client.post(
            self.feedback_url,
            {
                "assignment_id": self.assignment.pk,
                "rating": 4,
            },
            format="json",
        )
        self.assertEqual(forbidden_response.status_code, 403)

        self.client.force_authenticate(user=self.coordinator)
        invalid_response = self.client.post(
            self.feedback_url,
            {
                "assignment_id": self.assignment.pk,
                "rating": 4.5,
            },
            format="json",
        )
        self.assertEqual(invalid_response.status_code, 400)
        self.assertFalse(
            FacultyDutyFeedback.objects.filter(
                assignment=self.assignment,
            ).exists()
        )

    def test_feedback_reconstructs_snapshot_for_legacy_duties(self):
        self.assignment.ml_features = {}
        self.assignment.save(update_fields=["ml_features"])
        self.client.force_authenticate(user=self.coordinator)

        response = self.client.post(
            self.feedback_url,
            {
                "assignment_id": self.assignment.pk,
                "rating": 4,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assignment.refresh_from_db()
        self.assertEqual(
            set(self.assignment.ml_features),
            set(FACULTY_FEATURE_COLUMNS),
        )
        self.assertTrue(
            FacultyDutyFeedback.objects.filter(
                assignment=self.assignment,
            ).exists()
        )

    def test_coordinator_can_bulk_rate_duties_and_reconstruct_legacy_snapshot(self):
        legacy_assignment = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty,
            duty_type="RELIEVER",
            ml_features={},
        )
        self.client.force_authenticate(user=self.coordinator)

        response = self.client.post(
            self.feedback_url,
            {
                "assignment_ids": [
                    self.assignment.pk,
                    legacy_assignment.pk,
                ],
                "rating": 3,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 2)
        self.assertEqual(
            set(
                FacultyDutyFeedback.objects.filter(
                    assignment_id__in=[
                        self.assignment.pk,
                        legacy_assignment.pk,
                    ]
                ).values_list("assignment_id", flat=True)
            ),
            {self.assignment.pk, legacy_assignment.pk},
        )
        legacy_assignment.refresh_from_db()
        self.assertEqual(
            set(legacy_assignment.ml_features),
            set(FACULTY_FEATURE_COLUMNS),
        )

    def test_bulk_feedback_is_atomic_when_any_assignment_is_inactive(self):
        inactive_assignment = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty,
            duty_type="RELIEVER",
            status="CANCELLED",
        )
        self.client.force_authenticate(user=self.coordinator)

        response = self.client.post(
            self.feedback_url,
            {
                "assignment_ids": [
                    self.assignment.pk,
                    inactive_assignment.pk,
                ],
                "rating": 3,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            FacultyDutyFeedback.objects.filter(
                assignment__in=[
                    self.assignment,
                    inactive_assignment,
                ]
            ).exists()
        )

    def test_feedback_training_data_uses_only_snapshot_and_explicit_rating(self):
        FacultyDutyFeedback.objects.create(
            assignment=self.assignment,
            rating=4,
            submitted_by=self.coordinator,
        )
        unrated_assignment = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty,
            duty_type="RELIEVER",
            ml_features=self.assignment.ml_features,
        )
        cancelled_assignment = DutyAssignment.objects.create(
            timetable_entry=self.timetable_entry,
            faculty=self.faculty,
            duty_type="SUPERVISOR",
            status="CANCELLED",
            ml_features=self.assignment.ml_features,
        )
        FacultyDutyFeedback.objects.create(
            assignment=cancelled_assignment,
            rating=1,
            submitted_by=self.coordinator,
        )

        dataframe = build_feedback_training_dataset()

        self.assertEqual(len(dataframe), 1)
        self.assertEqual(dataframe.iloc[0]["assignment_id"], self.assignment.pk)
        self.assertEqual(dataframe.iloc[0]["suitability_score"], 80)
        self.assertNotIn(
            unrated_assignment.pk,
            dataframe["assignment_id"].tolist(),
        )

    @patch("duty_management.ml.train_faculty_model.joblib.dump")
    def test_training_refuses_insufficient_feedback_without_saving_model(
        self,
        dump_model,
    ):
        FacultyDutyFeedback.objects.create(
            assignment=self.assignment,
            rating=4,
            submitted_by=self.coordinator,
        )

        with self.assertRaisesMessage(
            ValueError,
            "Need at least 30 coordinator-rated duties",
        ):
            train_model()

        dump_model.assert_not_called()

    def test_faculty_report_does_not_expose_coordinator_feedback_metadata(self):
        self.assignment.status = "REPORTED"
        self.assignment.save(update_fields=["status"])
        FacultyDutyFeedback.objects.create(
            assignment=self.assignment,
            rating=5,
            submitted_by=self.coordinator,
        )
        self.client.force_authenticate(user=self.faculty_user)

        response = self.client.get(reverse("my-reported-duties"))

        self.assertEqual(response.status_code, 200)
        assignment = response.data["assignments"][0]
        self.assertNotIn("suitability_rating", assignment)
        self.assertNotIn("ml_feedback_eligible", assignment)


class FacultyAvailabilityTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.department = Department.objects.create(
            department_code="AVAIL",
            department_name="Availability Test Department",
        )

        self.coordinator_user = User.objects.create_user(
            username="availability_coordinator",
        )
        UserProfile.objects.create(
            user=self.coordinator_user,
            role=UserProfile.Role.EXAM_COORDINATOR,
        )

        self.faculty_user = User.objects.create_user(
            username="availability_faculty",
        )
        UserProfile.objects.create(
            user=self.faculty_user,
            role=UserProfile.Role.FACULTY,
        )
        self.faculty = Faculty.objects.create(
            employee_id="AVAIL-001",
            first_name="Test",
            last_name="Faculty",
            user=self.faculty_user,
            department=self.department,
        )

        self.other_faculty = Faculty.objects.create(
            employee_id="AVAIL-002",
            first_name="Other",
            last_name="Faculty",
            department=self.department,
        )
        self.availability_url = reverse("faculty-availability")

    def test_coordinator_can_save_availability_for_selected_faculty(self):
        self.client.force_authenticate(user=self.coordinator_user)

        response = self.client.post(
            self.availability_url,
            {
                "faculty_id": self.faculty.id,
                "date": "2099-10-22",
                "session": "MORNING",
                "reason": "Unavailable",
            },
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue(
            FacultyAvailability.objects.filter(
                faculty=self.faculty,
                date=date(2099, 10, 22),
                session="MORNING",
                status="UNAVAILABLE",
            ).exists()
        )

    def test_exact_leave_time_blocks_only_overlapping_exam(self):
        FacultyAvailability.objects.create(
            faculty=self.faculty,
            date=date(2099, 10, 22),
            session="MORNING",
            status="UNAVAILABLE",
            unavailable_from=time(9, 0),
            unavailable_until=time(11, 0),
            reason="Personal leave",
        )

        overlapping_entry = SimpleNamespace(
            exam_date=date(2099, 10, 22),
            start_time=time(10, 0),
            end_time=time(12, 0),
        )
        non_overlapping_entry = SimpleNamespace(
            exam_date=date(2099, 10, 22),
            start_time=time(11, 0),
            end_time=time(12, 0),
        )

        self.assertFalse(
            DutyRuleEngine(overlapping_entry).is_faculty_available(self.faculty)
        )
        self.assertTrue(
            DutyRuleEngine(non_overlapping_entry).is_faculty_available(self.faculty)
        )

    def test_coordinator_can_view_faculty_availability_for_timetable(self):
        FacultyAvailability.objects.create(
            faculty=self.other_faculty,
            date=date(2099, 10, 22),
            session="FULL_DAY",
            status="UNAVAILABLE",
        )
        self.client.force_authenticate(user=self.coordinator_user)

        response = self.client.get(self.availability_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(
            response.data[0]["faculty_id"],
            self.other_faculty.id,
        )

    def test_faculty_availability_is_saved_and_blocks_duty_generation(self):
        self.client.force_authenticate(user=self.faculty_user)
        response = self.client.post(
            self.availability_url,
            {
                "date": "2099-10-22",
                "session": "MORNING",
                "reason": "Unavailable",
            },
        )

        self.assertEqual(response.status_code, 201)
        timetable_entry = SimpleNamespace(
            exam_date=date(2099, 10, 22),
            start_time=time(9, 0),
        )
        rule_engine = DutyRuleEngine(timetable_entry)

        self.assertFalse(rule_engine.is_faculty_available(self.faculty))

    def test_full_day_unavailability_excludes_faculty_from_duties(self):
        exam_date = date(2099, 10, 22)
        FacultyAvailability.objects.create(
            faculty=self.faculty,
            date=exam_date,
            session="FULL_DAY",
            status="UNAVAILABLE",
            reason="Family function",
        )
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        subject = Subject.objects.create(
            subject_code="AVAIL-101",
            subject_name="Availability Test",
            department=self.department,
            semester=semester,
        )
        session = ExamSession.objects.create(
            session_name="Availability Test",
            academic_year="2099-00",
            start_date=exam_date,
            end_date=exam_date,
        )
        timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=exam_date,
            start_time=time(9, 0),
            end_time=time(12, 0),
            reporting_time=time(8, 30),
        )
        rule_engine = DutyRuleEngine(timetable_entry)

        self.assertFalse(
            rule_engine.is_valid_for_room(self.faculty, room=None)
        )
        self.assertNotIn(
            self.faculty,
            rule_engine.get_valid_session_faculty(),
        )

    def test_faculty_can_only_view_own_availability(self):
        own_record = FacultyAvailability.objects.create(
            faculty=self.faculty,
            date=date(2099, 10, 22),
            session="FULL_DAY",
            status="UNAVAILABLE",
        )
        FacultyAvailability.objects.create(
            faculty=self.other_faculty,
            date=date(2099, 10, 23),
            session="FULL_DAY",
            status="UNAVAILABLE",
        )
        self.client.force_authenticate(user=self.faculty_user)

        response = self.client.get(self.availability_url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["id"] for item in response.data], [own_record.id])

    def test_faculty_report_includes_exam_reporting_time_for_each_duty(self):
        exam_date = date(2099, 10, 22)
        semester = Semester.objects.create(
            semester_number=1,
            academic_year="2099-00",
        )
        subject = Subject.objects.create(
            subject_code="AVAIL-102",
            subject_name="Reporting Time Test",
            department=self.department,
            semester=semester,
        )
        session = ExamSession.objects.create(
            session_name="Reporting Time Test",
            academic_year="2099-00",
            start_date=exam_date,
            end_date=exam_date,
        )
        timetable_entry = ExamTimetableEntry.objects.create(
            exam_session=session,
            subject=subject,
            exam_date=exam_date,
            start_time=time(10, 0),
            end_time=time(13, 0),
            reporting_time=time(9, 30),
            faculty_reporting_time=time(8, 30),
            exam_type="MSBTE Written",
            exam_mode="ONLINE",
        )
        assignment = DutyAssignment.objects.create(
            timetable_entry=timetable_entry,
            faculty=self.faculty,
            duty_type="SUPERVISOR",
        )
        other_assignment = DutyAssignment.objects.create(
            timetable_entry=timetable_entry,
            faculty=self.other_faculty,
            duty_type="RELIEVER",
        )
        self.client.force_authenticate(user=self.faculty_user)

        response = self.client.get(reverse("faculty-report"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["assignments"]), 1)
        duty = response.data["assignments"][0]
        self.assertEqual(duty["id"], assignment.id)
        self.assertNotEqual(duty["id"], other_assignment.id)
        self.assertEqual(duty["timetable_entry_id"], timetable_entry.id)
        self.assertEqual(str(duty["reporting_time"]), "08:30:00")
        self.assertEqual(str(duty["faculty_reporting_time"]), "08:30:00")
        self.assertEqual(duty["subject"], "Reporting Time Test")
        self.assertEqual(duty["subject_code"], "AVAIL-102")
        self.assertEqual(duty["exam_type"], "MSBTE Written")
        self.assertEqual(duty["exam_mode"], "ONLINE")
