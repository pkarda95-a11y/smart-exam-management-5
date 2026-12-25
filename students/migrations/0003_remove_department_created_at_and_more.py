from django.db import migrations


class Migration(migrations.Migration):

    # This migration was already recorded in the database.
    # Keep the existing database data and schema unchanged.
    dependencies = [
        ("students", "0002_semester_student"),
    ]

    operations = []
