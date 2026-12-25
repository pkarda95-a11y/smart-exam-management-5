
from django.db import migrations


def remove_legacy_columns(apps, schema_editor):
    Faculty = apps.get_model("faculty", "Faculty")
    table_name = Faculty._meta.db_table
    connection = schema_editor.connection

    with connection.cursor() as cursor:
        columns = {
            column.name
            for column in connection.introspection.get_table_description(
                cursor, table_name
            )
        }

    quote = schema_editor.quote_name
    quoted_table = quote(table_name)

    for column_name in ("created_at", "updated_at"):
        if column_name in columns:
            schema_editor.execute(
                f"ALTER TABLE {quoted_table} DROP COLUMN {quote(column_name)}"
            )


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ("faculty", "0003_faculty_user"),
    ]

    operations = [
        migrations.RunPython(
            remove_legacy_columns,
            reverse_code=migrations.RunPython.noop,
            atomic=False,
        ),
    ]
