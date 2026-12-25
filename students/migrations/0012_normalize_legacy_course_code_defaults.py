from django.db import migrations


def normalize_legacy_course_code_defaults(apps, schema_editor):
    connection = schema_editor.connection
    quote = schema_editor.quote_name

    for table_name in ("students_student", "faculty_subject"):
        if table_name not in connection.introspection.table_names():
            continue

        with connection.cursor() as cursor:
            columns = {
                column.name
                for column in connection.introspection.get_table_description(
                    cursor,
                    table_name,
                )
            }

        if "course_code" not in columns or connection.vendor != "mysql":
            continue

        schema_editor.execute(
            f"ALTER TABLE {quote(table_name)} "
            f"ALTER COLUMN {quote('course_code')} SET DEFAULT ''"
        )


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("faculty", "0004_remove_legacy_faculty_timestamps"),
        ("students", "0011_student_year_of_study"),
    ]

    operations = [
        migrations.RunPython(
            normalize_legacy_course_code_defaults,
            reverse_code=migrations.RunPython.noop,
            atomic=False,
        ),
    ]
