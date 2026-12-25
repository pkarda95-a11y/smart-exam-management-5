from getpass import getpass

from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import UserProfile


class Command(BaseCommand):
    help = "Create an Exam Coordinator account with an interactively entered password."

    def handle(self, *args, **options):
        User = get_user_model()
        username = input("Username: ").strip()
        if not username:
            raise CommandError("Username cannot be empty.")
        if User.objects.filter(username=username).exists():
            raise CommandError("That username already exists.")

        first_name = input("First name: ").strip()
        last_name = input("Last name (optional): ").strip()
        email = input("Email (optional): ").strip()
        password = getpass("Password (input hidden): ")
        confirmation = getpass("Confirm password (input hidden): ")

        if password != confirmation:
            raise CommandError("Passwords do not match.")

        user = User(
            username=username,
            first_name=first_name,
            last_name=last_name,
            email=email,
        )
        try:
            password_validation.validate_password(password, user=user)
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error

        with transaction.atomic():
            user.set_password(password)
            user.save()
            UserProfile.objects.create(
                user=user,
                role=UserProfile.Role.EXAM_COORDINATOR,
                is_active=True,
            )

        self.stdout.write(
            self.style.SUCCESS("Exam Coordinator account created.")
        )
