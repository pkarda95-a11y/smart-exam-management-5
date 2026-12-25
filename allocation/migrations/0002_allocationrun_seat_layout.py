from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("allocation", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="allocationrun",
            name="seat_layout",
            field=models.CharField(
                choices=[("STRAIGHT", "Straight"), ("ZIGZAG", "Zig-zag")],
                default="STRAIGHT",
                max_length=20,
            ),
        ),
    ]
