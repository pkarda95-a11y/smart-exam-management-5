from django.db import migrations, models


def ensure_email_column(apps, schema_editor):
    Registration = apps.get_model("accounts", "StudentRegistrationOTP")
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, Registration._meta.db_table
            )
        }

    field = models.EmailField(blank=True, default="")
    field.set_attributes_from_name("email")
    field.model = Registration
    if field.column not in columns:
        schema_editor.add_field(Registration, field)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0006_studentregistrationotp_updated_at_legacy"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_email_column,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="studentregistrationotp",
                    name="email",
                    field=models.EmailField(
                        blank=True,
                        default="",
                        max_length=254,
                    ),
                ),
            ],
        ),
    ]
