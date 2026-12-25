import logging
from datetime import time, timedelta

from django.db.models import Count, Q

from duty_management.models import DutyAssignment
from .faculty_duty_predictor import FacultyDutyPredictor


logger = logging.getLogger(__name__)
_unverified_model_warning_logged = False


class FacultyDutyML:

    def __init__(
        self,
        faculty,
        timetable_entry,
    ):

        self.faculty = faculty

        self.timetable_entry = (
            timetable_entry
        )

        global _unverified_model_warning_logged
        try:
            self.predictor = FacultyDutyPredictor()
        except (FileNotFoundError, ValueError) as error:
            self.predictor = None
            if not _unverified_model_warning_logged:
                logger.warning(
                    "%s Faculty ML ranking is disabled until a "
                    "coordinator-rated model passes validation.",
                    error,
                )
                _unverified_model_warning_logged = True

    # -----------------------------------------------------
    # GET HISTORICAL FEATURES
    # -----------------------------------------------------

    def get_features(self):

        exam_date = (
            self.timetable_entry.exam_date
        )

        duties = (
            DutyAssignment.objects
            .filter(
                faculty=self.faculty,
                timetable_entry__exam_date__lt=exam_date,
            )
            .exclude(
                status__in=("CANCELLED", "REPLACED")
            )
        )

        recent_start = (
            exam_date -
            timedelta(days=30)
        )

        history = duties.aggregate(
            total_duties=Count("id"),
            supervisor_duties=Count(
                "id",
                filter=Q(duty_type="SUPERVISOR"),
            ),
            reliever_duties=Count(
                "id",
                filter=Q(duty_type="RELIEVER"),
            ),
            morning_duties=Count(
                "id",
                filter=Q(timetable_entry__start_time__lt=time(12, 0)),
            ),
            afternoon_duties=Count(
                "id",
                filter=Q(timetable_entry__start_time__gte=time(12, 0)),
            ),
            recent_duties=Count(
                "id",
                filter=Q(
                    timetable_entry__exam_date__gte=recent_start,
                    timetable_entry__exam_date__lt=exam_date,
                ),
            ),
        )

        previous_duties = (
            duties
            .filter(
                timetable_entry__exam_date__lt=exam_date
            )
            .order_by("-timetable_entry__exam_date")
            .values_list("timetable_entry__exam_date", flat=True)
        )

        last_duty_days = 999

        last_duty_date = previous_duties.first()
        if last_duty_date:
            last_duty_days = (exam_date - last_duty_date).days

        replacement_count = 0

        if hasattr(
            self.faculty,
            "replacement_requests_sent"
        ):

            replacement_count += (
                self.faculty
                .replacement_requests_sent
                .filter(
                    duty_assignment__timetable_entry__exam_date__lt=(
                        exam_date
                    )
                )
                .exclude(
                    duty_assignment__status__in=(
                        "CANCELLED",
                        "REPLACED",
                    )
                )
                .count()
            )

        if hasattr(
            self.faculty,
            "replacement_requests_received"
        ):

            replacement_count += (
                self.faculty
                .replacement_requests_received
                .filter(
                    duty_assignment__timetable_entry__exam_date__lt=(
                        exam_date
                    )
                )
                .exclude(
                    duty_assignment__status__in=(
                        "CANCELLED",
                        "REPLACED",
                    )
                )
                .count()
            )

        # -------------------------------------------------
        # CONSECUTIVE DUTIES
        # -------------------------------------------------

        consecutive_duties = 0

        if last_duty_days <= 1:

            consecutive_duties = 1

        return {
            "total_duties": history["total_duties"],
            "supervisor_duties": history["supervisor_duties"],
            "reliever_duties": history["reliever_duties"],
            "morning_duties": history["morning_duties"],
            "afternoon_duties": history["afternoon_duties"],
            "recent_duties": history["recent_duties"],
            "last_duty_days": last_duty_days,
            "replacement_count": replacement_count,
            "consecutive_duties": consecutive_duties,
        }

    # -----------------------------------------------------
    # ML PREDICTION
    # -----------------------------------------------------

    def predict_score(self, features=None):
        if features is None:
            features = self.get_features()

        if self.predictor is None:
            return 0.0

        return self.predictor.predict(
            total_duties=features[
                "total_duties"
            ],

            supervisor_duties=features[
                "supervisor_duties"
            ],

            reliever_duties=features[
                "reliever_duties"
            ],

            morning_duties=features[
                "morning_duties"
            ],

            afternoon_duties=features[
                "afternoon_duties"
            ],

            recent_duties=features[
                "recent_duties"
            ],

            last_duty_days=features[
                "last_duty_days"
            ],

            replacement_count=features[
                "replacement_count"
            ],

            consecutive_duties=features[
                "consecutive_duties"
            ],
        )

    # -----------------------------------------------------
    # COMPLETE RESULT
    # -----------------------------------------------------

    def predict(self):

        features = (
            self.get_features()
        )

        score = self.predict_score(features)

        return {
            "faculty_id": self.faculty.id,

            "employee_id": (
                self.faculty.employee_id
            ),

            "faculty_name": (
                f"{self.faculty.first_name} "
                f"{self.faculty.last_name}"
            ).strip(),

            "department_id": (
                self.faculty.department_id
            ),

            "score": score,

            "features": features,
        }