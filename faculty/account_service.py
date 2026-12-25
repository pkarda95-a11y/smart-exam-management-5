# File: backend/faculty/account_service.py

import secrets

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction

from rest_framework.exceptions import ValidationError

from accounts.models import UserProfile
from faculty.models import Faculty


User = get_user_model()


def generate_faculty_username(faculty):
    """
    Generate a unique username using the configured template.
    """

    template = getattr(
        settings,
        "FACULTY_USERNAME_TEMPLATE",
        "{employee_id}",
    )

    try:
        base = template.format(
            employee_id=faculty.employee_id,
            first_name=faculty.first_name,
            last_name=faculty.last_name,
        ).strip()
    except (KeyError, ValueError) as exc:
        raise ValidationError({
            "username": (
                "Faculty username template settings are invalid."
            )
        }) from exc

    if not base:
        raise ValidationError({
            "username": "A username could not be generated."
        })

    username = base
    suffix = 1

    while User.objects.filter(
        username__iexact=username
    ).exists():
        username = f"{base}{suffix}"
        suffix += 1

    return username


def generate_initial_password():
    """
    Generate a secure temporary password.
    """

    return secrets.token_urlsafe(16)


@transaction.atomic
def create_faculty_login(
    faculty,
    username=None,
    password=None,
    return_credentials=False,
):
    """
    Create a login for an active Faculty record.

    The operation creates the user, creates the Faculty role
    profile and links the user to the Faculty record atomically.
    """

    if not isinstance(faculty, Faculty):
        raise ValidationError({
            "faculty": "A valid faculty record is required."
        })

    # Lock the faculty record before linking a login.
    faculty = (
        Faculty.objects
        .select_for_update()
        .get(pk=faculty.pk)
    )

    if not faculty.is_active:
        raise ValidationError({
            "faculty": (
                "A login cannot be created for inactive faculty."
            )
        })

    if faculty.user_id:
        raise ValidationError({
            "detail": "This faculty record is already linked to a login."
        })

    username = (username or "").strip()

    if username:
        if User.objects.filter(
            username__iexact=username
        ).exists():
            raise ValidationError({
                "username": "This username already exists."
            })
    else:
        username = generate_faculty_username(faculty)

    generated_password = not password

    raw_password = (
        generate_initial_password()
        if generated_password
        else password
    )

    if len(raw_password) < 8:
        raise ValidationError({
            "password": (
                "The password must contain at least 8 characters."
            )
        })

    email = (faculty.email or "").strip()

    if email and User.objects.filter(
        email__iexact=email
    ).exists():
        raise ValidationError({
            "email": (
                "This email address is already registered to another account."
            )
        })

    user = User(
        username=username,
        email=email,
        first_name=faculty.first_name,
        last_name=faculty.last_name,
        is_active=True,
    )

    user.set_password(raw_password)
    user.save()

    UserProfile.objects.create(
        user=user,
        role=UserProfile.Role.FACULTY,
        mobile=faculty.mobile or "",
        is_active=True,
    )

    faculty.user = user
    faculty.save(update_fields=["user"])

    if return_credentials:
        return (
            user,
            raw_password if generated_password else None,
        )

    return user