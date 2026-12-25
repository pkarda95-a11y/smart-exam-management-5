from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("examinations", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="examtimetableentry",
            name="reporting_time",
            field=models.TimeField(blank=True, null=True),
        ),
    ]
