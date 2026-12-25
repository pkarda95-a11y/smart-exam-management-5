import csv

import pandas as pd

from duty_management.models import DutyAssignment, FacultyDutyFeedback


FACULTY_FEATURE_COLUMNS = [
    "total_duties",
    "supervisor_duties",
    "reliever_duties",
    "morning_duties",
    "afternoon_duties",
    "recent_duties",
    "last_duty_days",
    "replacement_count",
    "consecutive_duties",
]


def build_feedback_training_dataset():
    """Build model rows only from explicit coordinator ratings."""
    feedback = FacultyDutyFeedback.objects.select_related(
        "assignment",
        "assignment__timetable_entry",
    ).exclude(
        assignment__status__in=("CANCELLED", "REPLACED"),
    ).order_by(
        "assignment__timetable_entry_id",
        "assignment_id",
    )

    rows = []
    for item in feedback:
        features = item.assignment.ml_features
        if not isinstance(features, dict):
            continue
        if any(column not in features for column in FACULTY_FEATURE_COLUMNS):
            continue

        rows.append({
            **{
                column: features[column]
                for column in FACULTY_FEATURE_COLUMNS
            },
            "suitability_score": item.rating * 20,
            "faculty_id": item.assignment.faculty_id,
            "timetable_entry_id": (
                item.assignment.timetable_entry_id
            ),
            "assignment_id": item.assignment_id,
        })

    return pd.DataFrame(
        rows,
        columns=[
            *FACULTY_FEATURE_COLUMNS,
            "suitability_score",
            "faculty_id",
            "timetable_entry_id",
            "assignment_id",
        ],
    )


def generate_training_dataset(output_file):
    """
    Export historical faculty duty data.

    This dataset can later be used to train a real ML model.
    """

    duties = DutyAssignment.objects.filter(
        status__in=[
            "REPORTED",
            "REPLACED",
        ]
    ).select_related(
        "faculty",
        "faculty__department",
        "timetable_entry",
    )

    rows = []

    for duty in duties:

        faculty = duty.faculty
        timetable = duty.timetable_entry

        previous_duties = DutyAssignment.objects.filter(
            faculty=faculty,
            timetable_entry__exam_date__lt=timetable.exam_date,
        ).exclude(
            status="CANCELLED"
        )

        total_previous = previous_duties.count()

        morning_previous = previous_duties.filter(
            timetable_entry__start_time__lt="12:00:00"
        ).count()

        afternoon_previous = previous_duties.filter(
            timetable_entry__start_time__gte="12:00:00"
        ).count()

        rows.append(
            {
                "faculty_id": faculty.id,
                "department_id": faculty.department_id,
                "total_previous_duties": total_previous,
                "morning_previous_duties": morning_previous,
                "afternoon_previous_duties": afternoon_previous,
                "duty_type": duty.duty_type,
                "exam_date": timetable.exam_date,
                "session": (
                    "MORNING"
                    if timetable.start_time.hour < 12
                    else "AFTERNOON"
                ),
            }
        )

    fieldnames = [
        "faculty_id",
        "department_id",
        "total_previous_duties",
        "morning_previous_duties",
        "afternoon_previous_duties",
        "duty_type",
        "exam_date",
        "session",
    ]

    with open(
        output_file,
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames,
        )

        writer.writeheader()
        writer.writerows(rows)

    return len(rows)