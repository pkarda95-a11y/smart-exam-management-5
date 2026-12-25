from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("students", "0010_student_appearing_subjects"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="year_of_study",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
    ]
