import re
from collections import defaultdict

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import StudentRegistrationOTP
from students.models import Student


class Command(BaseCommand):
    help = (
        "Preview or convert existing student enrollment numbers to digits only."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Apply the conversion after checking for collisions.",
        )

    def handle(self, *args, **options):
        students = list(Student.objects.order_by("pk"))
        User = get_user_model()
        conversions = [
            (student, re.sub(r"[^0-9]", "", student.enrollment_number))
            for student in students
            if not re.fullmatch(r"[0-9]+", student.enrollment_number)
        ]
        username_updates = []

        destinations = defaultdict(list)
        for student, new_number in conversions:
            destinations[new_number].append(student.enrollment_number)
            user = User.objects.filter(
                username__iexact=student.enrollment_number
            ).first()
            if user:
                username_updates.append((user, new_number))

        collisions = {
            new_number: old_numbers
            for new_number, old_numbers in destinations.items()
            if not new_number
            or len(old_numbers) > 1
            or Student.objects.exclude(
                pk__in=[student.pk for student, _ in conversions]
            ).filter(enrollment_number=new_number).exists()
        }
        for user, new_number in username_updates:
            if new_number and User.objects.filter(
                username__iexact=new_number
            ).exclude(pk=user.pk).exists():
                collisions.setdefault(new_number, []).append(
                    f"username for {user.username}"
                )

        self.stdout.write("Enrollment number conversion preview:")
        for student, new_number in conversions:
            self.stdout.write(f"  {student.enrollment_number} -> {new_number or '[empty]'}")

        if collisions:
            self.stderr.write(self.style.ERROR(
                "Conversion stopped: empty or duplicate numeric enrollment "
                "numbers would result."
            ))
            for new_number, old_numbers in collisions.items():
                self.stderr.write(
                    f"  {new_number or '[empty]'}: {', '.join(old_numbers)}"
                )
            raise CommandError(
                "Resolve the listed enrollment collisions using the official "
                "college records, then run the command again."
            )

        if not options["apply"]:
            self.stdout.write(
                f"Preview only: {len(conversions)} records would change. "
                "Run with --apply to save these changes."
            )
            return

        with transaction.atomic():
            for student, new_number in conversions:
                old_number = student.enrollment_number
                student.enrollment_number = new_number
                student.save(update_fields=["enrollment_number", "updated_at"])
                StudentRegistrationOTP.objects.filter(
                    enrollment_number=old_number
                ).update(enrollment_number=new_number)
            for user, new_number in username_updates:
                user.username = new_number
                user.save(update_fields=["username"])

        self.stdout.write(self.style.SUCCESS(
            f"Updated {len(conversions)} student enrollment numbers and "
            "their registration records and matching legacy usernames."
        ))
