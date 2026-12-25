from django.db import migrations, models


def ensure_updated_at_column(apps, schema_editor):
    Registration = apps.get_model("accounts", "StudentRegistrationOTP")
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, Registration._meta.db_table
            )
        }

    field = models.DateTimeField(auto_now=True)
    field.set_attributes_from_name("updated_at")
    field.model = Registration
    if field.column not in columns:
        schema_editor.add_field(Registration, field)


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0005_alter_userprofile_role_coordinatorassignment"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_updated_at_column,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="studentregistrationotp",
                    name="updated_at",
                    field=models.DateTimeField(auto_now=True),
                ),
            ],
        ),
    ]
