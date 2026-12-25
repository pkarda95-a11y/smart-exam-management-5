from datetime import timedelta
import hashlib
import secrets

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import (
    CoordinatorAssignment,
    StudentRegistrationOTP,
    UserProfile,
)
from examinations.models import (
    ExamRoomAllocation,
    ExamSession,
    ExamTimetableEntry,
)
from faculty.models import Faculty, FacultySubject, Subject
from locations.models import Block, Campus, Floor, Room
from students.models import Department, Semester, Student


class Command(BaseCommand):
    help = (
        "Create clearly labeled demo students, staff, rooms, and exams. "
        "Demo student emails cannot receive registration OTPs."
    )

    @staticmethod
    def generate_username(role):
        User = get_user_model()
        prefix = f"demo_{role.casefold()}_"
        while True:
            username = prefix + secrets.token_hex(5)
            if not User.objects.filter(username__iexact=username).exists():
                return username

    def ensure_user(
        self,
        username,
        role,
        password,
        first_name,
        last_name,
        email,
    ):
        User = get_user_model()
        user = User.objects.filter(username=username).first()
        if user is None:
            user = User.objects.create_user(
                username=username,
                password=password,
                first_name=first_name,
                last_name=last_name,
                email=email,
            )
        else:
            user.set_password(password)
            user.save(update_fields=["password"])
        profile, created = UserProfile.objects.get_or_create(
            user=user,
            defaults={"role": role, "is_active": True},
        )
        if not created and profile.role != role:
            raise CommandError(
                f"User {username} already exists with another role."
            )
        return user

    def existing_demo_username(self, email, role):
        User = get_user_model()
        user = User.objects.filter(
            email=email,
            profile__role=role,
            profile__is_active=True,
        ).first()
        return user.username if user else self.generate_username(
            role.casefold()
        )

    @transaction.atomic
    def seed_records(self, password):
        User = get_user_model()
        for admin_user in User.objects.filter(is_superuser=True):
            UserProfile.objects.get_or_create(
                user=admin_user,
                defaults={
                    "role": UserProfile.Role.ADMIN,
                    "is_active": True,
                },
            )

        today = timezone.localdate()
        start_date = today + timedelta(days=30)
        end_date = start_date + timedelta(days=4)
        department, _ = Department.objects.get_or_create(
            department_code="DEMO-CSE",
            defaults={
                "department_name": "Demo Computer Engineering",
                "description": "Synthetic demo department.",
                "is_active": True,
            },
        )
        semester, _ = Semester.objects.get_or_create(
            semester_number=99,
            defaults={
                "academic_year": "DEMO-2026-27",
                "is_active": True,
            },
        )
        if semester.academic_year != "DEMO-2026-27":
            raise CommandError(
                "Semester 99 is already used by non-demo data; "
                "demo records were not created."
            )

        students = []
        credentials = []
        for number in range(1, 6):
            enrollment = f"DEMO-2026-{number:03d}"
            student, _ = Student.objects.get_or_create(
                enrollment_number=enrollment,
                defaults={
                    "first_name": f"Demo Student {number}",
                    "last_name": "Example",
                    "academic_year": "DEMO-2026-27",
                    "division": "DEMO-A",
                    "department": department,
                    "semester": semester,
                    "email": f"student{number}@example.invalid",
                    "is_active": True,
                },
            )
            if not student.academic_year:
                student.academic_year = "DEMO-2026-27"
                student.save(update_fields=["academic_year"])
            students.append(student)

            registration = (
                StudentRegistrationOTP.objects.filter(
                    enrollment_number=enrollment,
                    is_verified=True,
                )
                .order_by("-created_at")
                .first()
            )
            username = (
                registration.username.strip()
                if registration and registration.username.strip()
                else ""
            )
            student_user = User.objects.filter(username=username).first()
            if student_user is None:
                student_user = User.objects.filter(
                    username=enrollment,
                ).first()
                username = (
                    student_user.username
                    if student_user
                    else self.generate_username("student")
                )
            if student_user is None:
                student_user = User.objects.create_user(
                    username=username,
                    password=password,
                    first_name=student.first_name,
                    last_name=student.last_name,
                    email=student.email,
                )
            else:
                student_user.set_password(password)
                student_user.save(update_fields=["password"])
            profile, created = UserProfile.objects.get_or_create(
                user=student_user,
                defaults={
                    "role": UserProfile.Role.STUDENT,
                    "is_active": True,
                },
            )
            if not created and profile.role != UserProfile.Role.STUDENT:
                raise CommandError(
                    f"User {username} already exists with another role."
                )
            otp_marker = "sha256$" + hashlib.sha256(
                secrets.token_bytes(32)
            ).hexdigest()
            StudentRegistrationOTP.objects.update_or_create(
                enrollment_number=enrollment,
                defaults={
                    "username": username,
                    "mobile": "",
                    "email": student.email,
                    "otp": otp_marker,
                    "expires_at": timezone.now() + timedelta(days=3650),
                    "is_verified": True,
                    "attempts": 0,
                },
            )
            credentials.append((student_user.username, "Student"))

        subject, _ = Subject.objects.get_or_create(
            subject_code="DEMO-CSE-101",
            defaults={
                "subject_name": "Demo Computing Fundamentals",
                "department": department,
                "semester": semester,
                "is_active": True,
            },
        )
        faculty = Faculty.objects.filter(
            employee_id="DEMO-FAC-001",
        ).select_related("user").first()
        faculty_username = (
            faculty.user.username
            if faculty and faculty.user_id
            else self.generate_username("faculty")
        )
        faculty_user = self.ensure_user(
            faculty_username,
            UserProfile.Role.FACULTY,
            password,
            "Demo",
            "Faculty",
            "demo.faculty@example.invalid",
        )
        faculty, _ = Faculty.objects.get_or_create(
            employee_id="DEMO-FAC-001",
            defaults={
                "first_name": "Demo",
                "last_name": "Faculty",
                "user": faculty_user,
                "department": department,
                "email": faculty_user.email,
                "designation": "Demo Instructor",
                "is_active": True,
            },
        )
        if faculty.user_id is None:
            faculty.user = faculty_user
            faculty.save(update_fields=["user"])
        FacultySubject.objects.get_or_create(
            faculty=faculty,
            subject=subject,
            academic_year="DEMO-2026-27",
        )
        credentials.append((faculty_user.username, "Faculty"))

        campus, _ = Campus.objects.get_or_create(
            campus_name="DEMO Campus",
            defaults={"address": "Synthetic demo location", "is_active": True},
        )
        block, _ = Block.objects.get_or_create(
            campus=campus,
            block_code="DEMO",
            defaults={"block_name": "Demo Block", "is_active": True},
        )
        floor, _ = Floor.objects.get_or_create(
            block=block,
            floor_number=99,
            defaults={"floor_name": "Demo Floor", "is_active": True},
        )
        classroom, _ = Room.objects.get_or_create(
            floor=floor,
            room_number="DEMO-101",
            defaults={
                "location_code": "DEMO-CLASSROOM",
                "room_name": "Demo Classroom",
                "location_type": "CLASSROOM",
                "exam_mode": "WRITTEN",
                "capacity": 30,
                "is_active": True,
                "is_exam_room": True,
            },
        )
        lab, _ = Room.objects.get_or_create(
            floor=floor,
            room_number="DEMO-LAB-1",
            defaults={
                "location_code": "DEMO-ONLINE-LAB",
                "room_name": "Demo Online Lab",
                "location_type": "LAB",
                "exam_mode": "ONLINE",
                "capacity": 20,
                "computer_count": 20,
                "internet_available": True,
                "power_backup_available": True,
                "is_active": True,
                "is_exam_room": True,
            },
        )

        session, _ = ExamSession.objects.get_or_create(
            session_name="DEMO Examination Session",
            academic_year="DEMO-2026-27",
            defaults={
                "start_date": start_date,
                "end_date": end_date,
                "is_active": True,
            },
        )
        written_exam, _ = ExamTimetableEntry.objects.get_or_create(
            exam_session=session,
            subject=subject,
            exam_date=start_date,
            start_time="09:00",
            end_time="12:00",
            defaults={
                "exam_type": "DEMO",
                "exam_mode": "WRITTEN",
                "reporting_time": "08:30",
            },
        )
        online_exam, _ = ExamTimetableEntry.objects.get_or_create(
            exam_session=session,
            subject=subject,
            exam_date=end_date,
            start_time="13:00",
            end_time="15:00",
            defaults={
                "exam_type": "DEMO",
                "exam_mode": "ONLINE",
                "reliever_required": False,
                "reporting_time": "12:30",
            },
        )
        ExamRoomAllocation.objects.get_or_create(
            timetable_entry=written_exam,
            room=classroom,
            defaults={"student_count": len(students)},
        )
        ExamRoomAllocation.objects.get_or_create(
            timetable_entry=online_exam,
            room=lab,
            defaults={"student_count": len(students)},
        )

        director_username = self.existing_demo_username(
            "demo.director@example.invalid",
            UserProfile.Role.DIRECTOR,
        )
        director = self.ensure_user(
            director_username,
            UserProfile.Role.DIRECTOR,
            password,
            "Demo",
            "Director",
            "demo.director@example.invalid",
        )
        coordinator_username = self.existing_demo_username(
            "demo.coordinator@example.invalid",
            UserProfile.Role.EXAM_COORDINATOR,
        )
        coordinator = self.ensure_user(
            coordinator_username,
            UserProfile.Role.EXAM_COORDINATOR,
            password,
            "Demo",
            "Coordinator",
            "demo.coordinator@example.invalid",
        )
        CoordinatorAssignment.objects.get_or_create(
            assignment_type="EXAM_COORDINATOR",
            defaults={"user": coordinator, "assigned_by": director},
        )
        credentials.extend([
            (director.username, "Director"),
            (coordinator.username, "Exam Coordinator"),
        ])
        return len(students), credentials

    def handle(self, *args, **options):
        password = secrets.token_urlsafe(24)

        student_count, credentials = self.seed_records(password)
        self.stdout.write(self.style.SUCCESS(
            "Demo data created or verified."
        ))
        self.stdout.write(f"Demo students: {student_count}")
        self.stdout.write("Generated demo login credentials:")
        for username, role in credentials:
            self.stdout.write(f"  {role}: {username}")
        self.stdout.write(f"Shared demo-only password: {password}")
        self.stdout.write(
            "These are synthetic demo-only accounts; student OTP verification "
            "is pre-verified because the .invalid email addresses cannot "
            "receive mail."
        )
        self.stdout.write(
            "All newly created demo accounts use the same shared password. "
            "Do not reuse it for real accounts."
        )
