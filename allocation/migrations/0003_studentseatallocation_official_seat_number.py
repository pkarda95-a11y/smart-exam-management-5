from django.db import migrations, models


def copy_official_seat_numbers(apps, schema_editor):
    StudentSeatAllocation = apps.get_model(
        "allocation",
        "StudentSeatAllocation",
    )
    allocations = StudentSeatAllocation.objects.select_related(
        "student"
    ).iterator(chunk_size=500)
    updates = []

    for allocation in allocations:
        seat_number = allocation.student.seat_number or ""
        if allocation.official_seat_number != seat_number:
            allocation.official_seat_number = seat_number
            updates.append(allocation)

        if len(updates) >= 500:
            StudentSeatAllocation.objects.bulk_update(
                updates,
                ["official_seat_number"],
            )
            updates.clear()

    if updates:
        StudentSeatAllocation.objects.bulk_update(
            updates,
            ["official_seat_number"],
        )


class Migration(migrations.Migration):

    dependencies = [
        ("allocation", "0002_allocationrun_seat_layout"),
    ]

    operations = [
        migrations.AddField(
            model_name="studentseatallocation",
            name="official_seat_number",
            field=models.CharField(blank=True, default="", max_length=50),
            preserve_default=False,
        ),
        migrations.RunPython(
            copy_official_seat_numbers,
            migrations.RunPython.noop,
        ),
    ]
