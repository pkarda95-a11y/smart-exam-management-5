import math
import os
from functools import lru_cache

import joblib
import pandas as pd


@lru_cache(maxsize=4)
def _load_saved_model(model_path, modified_at):
    del modified_at
    saved_model = joblib.load(model_path)
    if not isinstance(saved_model, dict):
        raise ValueError("Saved faculty model has no training metadata.")

    try:
        return (
            saved_model["model"],
            saved_model["features"],
            saved_model["training_source"],
            saved_model["validation"],
        )
    except KeyError as error:
        raise ValueError(
            "Saved faculty model is unverified; coordinator-rated "
            "training data is required."
        ) from error


class FacultyDutyPredictor:

    def __init__(self):

        current_file = os.path.abspath(
            __file__
        )

        model_path = os.path.join(
            os.path.dirname(current_file),
            "trained_model.pkl"
        )

        if not os.path.exists(model_path):

            raise FileNotFoundError(
                "trained_model.pkl not found. "
                "Run train_faculty_model.py first."
            )

        (
            self.model,
            self.features,
            training_source,
            validation,
        ) = _load_saved_model(
            model_path,
            os.path.getmtime(model_path),
        )
        if training_source != "coordinator_rated_duties":
            raise ValueError(
                "Saved faculty model was not trained from coordinator "
                "feedback."
            )
        if not isinstance(validation, dict):
            raise ValueError(
                "Saved faculty model has no validation results."
            )
        try:
            model_mae = float(validation["mean_absolute_error"])
            baseline_mae = float(
                validation["baseline_mean_absolute_error"]
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(
                "Saved faculty model is missing valid baseline "
                "validation results."
            ) from error
        if (
            not math.isfinite(model_mae)
            or not math.isfinite(baseline_mae)
            or model_mae >= baseline_mae
        ):
            raise ValueError(
                "Saved faculty model does not have validation results "
                "that outperform the baseline."
            )

    def predict(
        self,
        total_duties,
        supervisor_duties,
        reliever_duties,
        morning_duties,
        afternoon_duties,
        recent_duties,
        last_duty_days,
        replacement_count,
        consecutive_duties,
    ):

        values = {
            "total_duties": total_duties,
            "supervisor_duties": supervisor_duties,
            "reliever_duties": reliever_duties,
            "morning_duties": morning_duties,
            "afternoon_duties": afternoon_duties,
            "recent_duties": recent_duties,
            "last_duty_days": last_duty_days,
            "replacement_count": replacement_count,
            "consecutive_duties": consecutive_duties,
        }

        dataframe = pd.DataFrame(
            [values],
            columns=self.features,
        )

        prediction = self.model.predict(
            dataframe
        )[0]

        return round(
            max(
                0,
                min(
                    100,
                    float(prediction)
                )
            ),
            2
        )