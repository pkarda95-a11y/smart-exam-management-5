from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("examinations", "0004_merge_time_of_day_sessions"),
    ]

    operations = [
        migrations.AddField(
            model_name="examtimetableentry",
            name="faculty_reporting_time",
            field=models.TimeField(blank=True, null=True),
        ),
    ]
