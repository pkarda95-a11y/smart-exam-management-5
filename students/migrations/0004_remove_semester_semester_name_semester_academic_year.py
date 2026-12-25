from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("students", "0003_remove_department_created_at_and_more"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RemoveField(
                    model_name="semester",
                    name="semester_name",
                ),
                migrations.AddField(
                    model_name="semester",
                    name="academic_year",
                    field=models.CharField(max_length=20),
                ),
            ],
        ),
    ]
