from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("faculty", "0004_remove_legacy_faculty_timestamps"),
        ("students", "0008_student_course_code_legacy"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="backlog_subjects",
            field=models.ManyToManyField(
                blank=True,
                related_name="backlog_students",
                to="faculty.subject",
            ),
        ),
    ]
