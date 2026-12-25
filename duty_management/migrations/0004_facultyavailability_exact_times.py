from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('duty_management', '0003_constrain_faculty_duty_feedback_rating'),
    ]

    operations = [
        migrations.AddField(
            model_name='facultyavailability',
            name='unavailable_from',
            field=models.TimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='facultyavailability',
            name='unavailable_until',
            field=models.TimeField(blank=True, null=True),
        ),
    ]
