from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("faculty", "0001_initial"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RemoveField(
                    model_name="faculty",
                    name="created_at",
                ),
                migrations.RemoveField(
                    model_name="faculty",
                    name="updated_at",
                ),
            ],
        ),
    ]
