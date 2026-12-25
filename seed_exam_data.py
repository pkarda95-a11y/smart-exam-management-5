
"""
Restore missing Faculty and Department records from the existing JSON backup.

- Does not hardcode faculty names or IDs in Python.
- Reads records from backup_before_seed_cleanup.json.
- Does not overwrite or delete existing records.
- Matches departments by department_code and faculty by employee_id.
- Supports --dry-run to preview changes.

Run from the backend directory:
    python seed_exam_data.py --dry-run
    python seed_exam_data.py
"""

import argparse
import json
import os
import sys
from pathlib import Path

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from django.db import connection, transaction
from faculty.models import Faculty
from students.models import Department


BACKUP_FILE = (
    Path(__file__).resolve().parent
    / "backup_before_seed_cleanup.json"
)


def load_backup():
    """Load and validate the existing Django JSON backup."""
    if not BACKUP_FILE.is_file():
        raise FileNotFoundError(
            f"Backup file not found: {BACKUP_FILE}"
        )

    with BACKUP_FILE.open("r", encoding="utf-8") as file:
        records = json.load(file)

    if not isinstance(records, list):
        raise ValueError(
            "The backup must contain a Django JSON fixture list."
        )

    return records


def normalize_pk(value):
    """Normalize fixture primary keys for reliable matching."""
    if value is None:
        return None

    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def restore_records(dry_run=False):
    records = load_backup()

    department_records = [
        row for row in records
        if row.get("model", "").lower() == "students.department"
    ]

    faculty_records = [
        row for row in records
        if row.get("model", "").lower() == "faculty.faculty"
    ]

    if not faculty_records:
        raise ValueError(
            "The backup contains no Faculty records."
        )

    departments_created = 0
    faculty_created = 0
    skipped = 0

    # Map backup department IDs to existing or newly created records.
    department_map = {}
    pending_departments = {}

    for row in department_records:
        fields = row.get("fields", {})
        fixture_pk = normalize_pk(row.get("pk"))

        code = str(
            fields.get("department_code") or ""
        ).strip()

        name = str(
            fields.get("department_name") or ""
        ).strip()

        if fixture_pk is None or not code or not name:
            skipped += 1
            continue

        department = Department.objects.filter(
            department_code=code
        ).first()

        if department:
            department_map[fixture_pk] = department
            continue

        if dry_run:
            pending_departments[fixture_pk] = {
                "department_code": code,
                "department_name": name,
            }
            departments_created += 1
            continue

        department = Department.objects.create(
            department_code=code,
            department_name=name,
            description=fields.get("description") or "",
            is_active=fields.get("is_active", True),
        )

        department_map[fixture_pk] = department
        departments_created += 1

    for row in faculty_records:
        fields = row.get("fields", {})

        employee_id = str(
            fields.get("employee_id") or ""
        ).strip()

        first_name = str(
            fields.get("first_name") or ""
        ).strip()

        if not employee_id or not first_name:
            skipped += 1
            continue

        # Preserve existing faculty records.
        if Faculty.objects.filter(
            employee_id=employee_id
        ).exists():
            skipped += 1
            continue

        department_pk = normalize_pk(
            fields.get("department")
        )

        department = department_map.get(department_pk)

        # In dry-run mode, a department may be planned but not created.
        planned_department = pending_departments.get(
            department_pk
        )

        if department is None and not planned_department:
            skipped += 1
            print(
                f"SKIP {employee_id}: department "
                f"{department_pk!r} cannot be resolved."
            )
            continue

        if dry_run:
            faculty_created += 1
            continue

        # Resolve a department by its stable code when needed.
        if department is None:
            department = Department.objects.filter(
                department_code=planned_department[
                    "department_code"
                ]
            ).first()

        if department is None:
            skipped += 1
            print(
                f"SKIP {employee_id}: department not found."
            )
            continue

        Faculty.objects.create(
            employee_id=employee_id,
            first_name=first_name,
            last_name=fields.get("last_name") or "",
            department=department,
            email=fields.get("email") or "",
            mobile=fields.get("mobile") or "",
            designation=fields.get("designation") or "",
            is_active=fields.get("is_active", True),
            # Never restore old login/account links from a backup.
            user=None,
        )

        faculty_created += 1

    return departments_created, faculty_created, skipped


def main():
    parser = argparse.ArgumentParser(
        description="Restore missing records from the existing backup."
    )

    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview additions without writing to the database.",
    )

    args = parser.parse_args()

    try:
        connection.ensure_connection()

        print("SMART EXAM MANAGEMENT — FACULTY RESTORE")
        print(f"Database engine: {connection.settings_dict['ENGINE']}")
        print(f"Database: {connection.settings_dict['NAME']}")
        print(f"Backup: {BACKUP_FILE}")
        print(
            "Mode: DRY RUN"
            if args.dry_run
            else "Mode: RESTORE"
        )

        if args.dry_run:
            departments, faculty, skipped = restore_records(
                dry_run=True
            )
        else:
            # All database changes succeed together or roll back together.
            with transaction.atomic():
                departments, faculty, skipped = restore_records(
                    dry_run=False
                )

        print(f"\nDepartments to create/created: {departments}")
        print(f"Faculty to create/created: {faculty}")
        print(f"Skipped existing or invalid records: {skipped}")
        print(
            "Faculty currently in database:",
            Faculty.objects.count(),
        )

        if args.dry_run:
            print(
                "\nPreview only. No database records were changed."
            )
            print(
                "If the preview is correct, run "
                "'python seed_exam_data.py'."
            )
        else:
            print("\nRestore completed successfully.")

    except Exception as error:
        print(f"\nERROR: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
