from django.db import migrations, models


def ensure_student_academic_year(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    connection = schema_editor.connection
    table_name = Student._meta.db_table
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    field = models.CharField(max_length=20, blank=True, default="")
    field.set_attributes_from_name("academic_year")
    field.model = Student
    if field.column not in columns:
        schema_editor.add_field(Student, field)


class Migration(migrations.Migration):
    dependencies = [
        ("students", "0006_student_division"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_student_academic_year,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="student",
                    name="academic_year",
                    field=models.CharField(
                        blank=True,
                        default="",
                        max_length=20,
                    ),
                ),
            ],
        ),
    ]
