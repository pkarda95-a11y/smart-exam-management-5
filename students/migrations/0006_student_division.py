from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("students", "0005_ensure_semester_academic_year_column"),
    ]

    operations = [
        migrations.AddField(
            model_name="student",
            name="division",
            field=models.CharField(blank=True, max_length=30),
        ),
    ]
