from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("faculty", "0004_remove_legacy_faculty_timestamps"),
        ("students", "0009_student_backlog_subjects"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="appearing_subjects",
            field=models.ManyToManyField(
                blank=True,
                related_name="appearing_students",
                to="faculty.subject",
            ),
        ),
    ]
