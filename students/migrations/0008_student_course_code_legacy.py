from django.db import migrations, models


def ensure_course_code_column(apps, schema_editor):
    Student = apps.get_model("students", "Student")
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, Student._meta.db_table
            )
        }

    field = models.CharField(max_length=50, blank=True, default="")
    field.set_attributes_from_name("course_code")
    field.model = Student
    if field.column not in columns:
        schema_editor.add_field(Student, field)


class Migration(migrations.Migration):
    dependencies = [
        ("students", "0007_student_academic_year_legacy"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(
                    ensure_course_code_column,
                    reverse_code=migrations.RunPython.noop,
                ),
            ],
            state_operations=[
                migrations.AddField(
                    model_name="student",
                    name="course_code",
                    field=models.CharField(
                        blank=True,
                        default="",
                        max_length=50,
                    ),
                ),
            ],
        ),
    ]
