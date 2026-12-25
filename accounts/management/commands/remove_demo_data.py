from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import (
    CoordinatorAssignment,
    StudentRegistrationOTP,
    UserProfile,
)
from examinations.models import ExamSession
from faculty.models import Faculty, Subject
from locations.models import Block, Campus, Floor, Room
from students.models import Department, Semester, Student


DEMO_ENROLLMENT_PREFIX = "DEMO-2026-"
DEMO_STUDENT_EMAILS = [
    f"student{number}@example.invalid"
    for number in range(1, 6)
]


class Command(BaseCommand):
    help = "Remove only records created by the seed_demo_data command."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show the matching demo records without deleting them.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Delete the matching seeded demo records.",
        )

    def handle(self, *args, **options):
        if options["dry_run"] == options["confirm"]:
            raise CommandError("Choose exactly one of --dry-run or --confirm.")

        User = get_user_model()
        demo_session = ExamSession.objects.filter(
            session_name="DEMO Examination Session",
            academic_year="DEMO-2026-27",
        )
        demo_students = Student.objects.filter(
            enrollment_number__startswith=DEMO_ENROLLMENT_PREFIX,
            academic_year="DEMO-2026-27",
        )
        demo_faculty = Faculty.objects.filter(employee_id="DEMO-FAC-001")
        demo_subjects = Subject.objects.filter(
            subject_code="DEMO-CSE-101",
        )
        demo_department = Department.objects.filter(
            department_code="DEMO-CSE",
            department_name="Demo Computer Engineering",
        )
        demo_semester = Semester.objects.filter(
            semester_number=99,
            academic_year="DEMO-2026-27",
        )
        demo_campus = Campus.objects.filter(campus_name="DEMO Campus")
        demo_users = User.objects.filter(
            email__in=[
                *DEMO_STUDENT_EMAILS,
                "demo.faculty@example.invalid",
                "demo.director@example.invalid",
                "demo.coordinator@example.invalid",
            ],
            is_superuser=False,
            profile__role__in=[
                UserProfile.Role.STUDENT,
                UserProfile.Role.FACULTY,
                UserProfile.Role.DIRECTOR,
                UserProfile.Role.EXAM_COORDINATOR,
            ],
        ).distinct()

        matched_counts = {
            "exam sessions": demo_session.count(),
            "students": demo_students.count(),
            "faculty": demo_faculty.count(),
            "subjects": demo_subjects.count(),
            "departments": demo_department.count(),
            "semesters": demo_semester.count(),
            "campuses": demo_campus.count(),
            "demo accounts": demo_users.count(),
            "registration records": StudentRegistrationOTP.objects.filter(
                enrollment_number__startswith=DEMO_ENROLLMENT_PREFIX,
            ).count(),
        }
        for label, count in matched_counts.items():
            self.stdout.write(f"{label}: {count}")

        if options["dry_run"]:
            self.stdout.write("Dry run only; no records were deleted.")
            return

        with transaction.atomic():
            demo_session.delete()

            registrations = StudentRegistrationOTP.objects.filter(
                enrollment_number__startswith=DEMO_ENROLLMENT_PREFIX,
            )
            usernames_by_enrollment = {
                row.enrollment_number: row.username.strip()
                for row in registrations
            }
            for student in demo_students:
                if student.seat_allocations.exists():
                    self.stdout.write(
                        self.style.WARNING(
                            f"Kept {student.enrollment_number}: it has saved seats."
                        )
                    )
                    continue

                enrollment = student.enrollment_number
                student.delete()
                StudentRegistrationOTP.objects.filter(
                    enrollment_number=enrollment,
                ).delete()
                username = usernames_by_enrollment.get(enrollment, "")
                if username:
                    user = User.objects.filter(
                        username__iexact=username,
                        email__in=DEMO_STUDENT_EMAILS,
                        profile__role=UserProfile.Role.STUDENT,
                        is_superuser=False,
                    ).first()
                    if user and not StudentRegistrationOTP.objects.filter(
                        username__iexact=username,
                    ).exists():
                        user.delete()

            for faculty in demo_faculty:
                if not faculty.exam_duties.exists():
                    faculty.delete()
                else:
                    self.stdout.write(
                        self.style.WARNING(
                            f"Kept faculty {faculty.employee_id}: it has saved duties."
                        )
                    )

            for subject in demo_subjects:
                has_non_demo_students = (
                    subject.appearing_students.exclude(
                        enrollment_number__startswith=DEMO_ENROLLMENT_PREFIX,
                    ).exists()
                    or subject.backlog_students.exclude(
                        enrollment_number__startswith=DEMO_ENROLLMENT_PREFIX,
                    ).exists()
                )
                has_other_references = (
                    subject.exam_entries.exists()
                    or subject.faculty_assignments.exists()
                    or has_non_demo_students
                )
                if not has_other_references:
                    subject.delete()

            for room in Room.objects.filter(
                location_code__in=["DEMO-CLASSROOM", "DEMO-ONLINE-LAB"],
            ):
                if not (
                    room.exam_allocations.exists()
                    or room.exam_duties.exists()
                    or room.student_seat_allocations.exists()
                ):
                    room.delete()
                else:
                    self.stdout.write(
                        self.style.WARNING(
                            f"Kept room {room.location_code}: it has saved exam records."
                        )
                    )

            for floor in Floor.objects.filter(
                block__campus__campus_name="DEMO Campus",
                floor_number=99,
            ):
                if not floor.rooms.exists():
                    floor.delete()
            for block in Block.objects.filter(
                campus__campus_name="DEMO Campus",
                block_code="DEMO",
            ):
                if not block.floors.exists():
                    block.delete()
            for campus in demo_campus:
                if not campus.blocks.exists():
                    campus.delete()

            demo_staff = User.objects.filter(
                email__in=[
                    "demo.faculty@example.invalid",
                    "demo.director@example.invalid",
                    "demo.coordinator@example.invalid",
                ],
                is_superuser=False,
                profile__role__in=[
                    UserProfile.Role.FACULTY,
                    UserProfile.Role.DIRECTOR,
                    UserProfile.Role.EXAM_COORDINATOR,
                ],
            ).distinct()
            CoordinatorAssignment.objects.filter(
                user__in=demo_staff,
            ).delete()
            CoordinatorAssignment.objects.filter(
                assigned_by__in=demo_staff,
            ).delete()
            for user in demo_staff:
                if not Faculty.objects.filter(user=user).exists():
                    user.delete()

            for department in demo_department:
                if not (
                    department.students.exists()
                    or department.faculty_members.exists()
                    or department.subjects.exists()
                ):
                    department.delete()
            for semester in demo_semester:
                if not (semester.students.exists() or semester.subjects.exists()):
                    semester.delete()

        self.stdout.write(self.style.SUCCESS(
            "Seeded demo data cleanup completed; real records were kept."
        ))
