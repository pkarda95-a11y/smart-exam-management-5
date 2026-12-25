from django.db import migrations
from django.db.models.functions import Lower


TIME_OF_DAY_NAMES = ("morning", "afternoon", "full_day")


def merge_time_of_day_sessions(apps, schema_editor):
    ExamSession = apps.get_model("examinations", "ExamSession")
    ExamTimetableEntry = apps.get_model(
        "examinations",
        "ExamTimetableEntry",
    )
    database = schema_editor.connection.alias

    sessions = ExamSession.objects.using(database)
    time_of_day_sessions = sessions.annotate(
        normalized_name=Lower("session_name")
    ).filter(
        is_active=True,
        normalized_name__in=TIME_OF_DAY_NAMES,
    )
    years = (
        time_of_day_sessions
        .values_list("academic_year", flat=True)
        .distinct()
    )

    for academic_year in years:
        time_of_day_sessions = list(
            sessions.annotate(
                normalized_name=Lower("session_name")
            ).filter(
                is_active=True,
                academic_year=academic_year,
                normalized_name__in=TIME_OF_DAY_NAMES,
            )
        )
        canonical_sessions = list(
            sessions.annotate(
                normalized_name=Lower("session_name")
            )
            .filter(
                is_active=True,
                academic_year=academic_year,
            )
            .exclude(normalized_name__in=TIME_OF_DAY_NAMES)
        )

        if len(canonical_sessions) != 1:
            continue

        canonical = canonical_sessions[0]
        for time_of_day_session in time_of_day_sessions:
            entry_dates = list(
                ExamTimetableEntry.objects.using(database)
                .filter(exam_session_id=time_of_day_session.pk)
                .values_list("exam_date", flat=True)
            )
            ExamTimetableEntry.objects.using(database).filter(
                exam_session_id=time_of_day_session.pk
            ).update(exam_session_id=canonical.pk)
            if entry_dates:
                canonical.start_date = min(
                    canonical.start_date,
                    min(entry_dates),
                )
                canonical.end_date = max(
                    canonical.end_date,
                    max(entry_dates),
                )
            time_of_day_session.is_active = False
            time_of_day_session.save(
                using=database,
                update_fields=("is_active",),
            )

        canonical.save(
            using=database,
            update_fields=("start_date", "end_date"),
        )


class Migration(migrations.Migration):
    dependencies = [
        ("examinations", "0003_examtimetableentry_exam_mode_and_more"),
    ]

    operations = [
        migrations.RunPython(
            merge_time_of_day_sessions,
            migrations.RunPython.noop,
        ),
    ]
