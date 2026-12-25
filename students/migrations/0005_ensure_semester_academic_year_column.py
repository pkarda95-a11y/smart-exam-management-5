from django.db import migrations


def ensure_academic_year_column(apps, schema_editor):
    Semester = apps.get_model("students", "Semester")
    connection = schema_editor.connection
    table_name = Semester._meta.db_table
    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }
    academic_year = Semester._meta.get_field("academic_year")

    if academic_year.column in columns:
        return

    nullable_academic_year = academic_year.clone()
    nullable_academic_year.set_attributes_from_name(academic_year.name)
    nullable_academic_year.null = True
    schema_editor.add_field(Semester, nullable_academic_year)

    Semester._base_manager.using(connection.alias).filter(
        academic_year__isnull=True
    ).update(academic_year="")

    schema_editor.alter_field(
        Semester, nullable_academic_year, academic_year, strict=True
    )


class Migration(migrations.Migration):
    dependencies = [
        ("students", "0004_remove_semester_semester_name_semester_academic_year"),
    ]

    operations = [
        migrations.RunPython(
            ensure_academic_year_column,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
