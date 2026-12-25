from pathlib import Path

import joblib
import numpy as np
from django.conf import settings
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import GroupKFold

from duty_management.ml.training_data import (
    FACULTY_FEATURE_COLUMNS,
    build_feedback_training_dataset,
)


MODEL_PATH = (
    Path(settings.BASE_DIR)
    / "duty_management"
    / "ml"
    / "trained_model.pkl"
)
MIN_FEEDBACK_SAMPLES = 30
MIN_RATED_FACULTY = 5
MIN_RATED_EXAMS = 5
CV_FOLDS = 5


def build_model():
    return RandomForestRegressor(
        n_estimators=200,
        max_depth=8,
        min_samples_leaf=2,
        random_state=42,
        n_jobs=-1,
    )


def train_model():
    """Train only on coordinator-rated real duties, never generated labels."""
    dataframe = build_feedback_training_dataset()
    sample_count = len(dataframe)
    faculty_count = int(dataframe["faculty_id"].nunique())
    exam_count = int(dataframe["timetable_entry_id"].nunique())

    if sample_count < MIN_FEEDBACK_SAMPLES:
        raise ValueError(
            f"Need at least {MIN_FEEDBACK_SAMPLES} coordinator-rated duties; "
            f"found {sample_count}."
        )
    if faculty_count < MIN_RATED_FACULTY:
        raise ValueError(
            f"Ratings must cover at least {MIN_RATED_FACULTY} faculty; "
            f"found {faculty_count}."
        )
    if exam_count < MIN_RATED_EXAMS:
        raise ValueError(
            f"Ratings must cover at least {MIN_RATED_EXAMS} exam entries; "
            f"found {exam_count}."
        )

    features = dataframe[FACULTY_FEATURE_COLUMNS]
    targets = dataframe["suitability_score"].astype(float)
    groups = dataframe["timetable_entry_id"]
    folds = GroupKFold(n_splits=min(CV_FOLDS, exam_count))
    fold_errors = []
    baseline_errors = []

    for train_indices, test_indices in folds.split(features, targets, groups):
        model = build_model()
        model.fit(
            features.iloc[train_indices],
            targets.iloc[train_indices],
        )
        predictions = model.predict(features.iloc[test_indices])
        fold_errors.append(
            mean_absolute_error(targets.iloc[test_indices], predictions)
        )
        baseline = float(targets.iloc[train_indices].mean())
        baseline_errors.append(
            mean_absolute_error(
                targets.iloc[test_indices],
                np.full(len(test_indices), baseline),
            )
        )

    validation = {
        "cross_validation_folds": len(fold_errors),
        "rated_assignments": sample_count,
        "rated_faculty": faculty_count,
        "rated_exam_entries": exam_count,
        "mean_absolute_error": float(np.mean(fold_errors)),
        "baseline_mean_absolute_error": float(np.mean(baseline_errors)),
    }
    if (
        validation["mean_absolute_error"]
        >= validation["baseline_mean_absolute_error"]
    ):
        return {
            "model_saved": False,
            "model_path": str(MODEL_PATH),
            **validation,
        }

    final_model = build_model()
    final_model.fit(features, targets)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model": final_model,
            "features": FACULTY_FEATURE_COLUMNS,
            "model_type": "FACULTY_DUTY_RANKER",
            "training_source": "coordinator_rated_duties",
            "validation": validation,
        },
        MODEL_PATH,
    )
    return {
        "model_saved": True,
        "model_path": str(MODEL_PATH),
        **validation,
    }
