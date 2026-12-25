from django.core.management.base import BaseCommand, CommandError

from duty_management.ml.faculty_duty_predictor import (
    _load_saved_model,
)
from duty_management.ml.train_faculty_model import train_model


class Command(BaseCommand):
    help = "Train faculty duty ranking from coordinator-rated duties."

    def handle(self, *args, **options):
        try:
            result = train_model()
        except (ValueError, OSError) as error:
            raise CommandError(str(error)) from error

        if result["model_saved"]:
            _load_saved_model.cache_clear()
            self.stdout.write(
                self.style.SUCCESS(
                    "Validated faculty duty model trained and activated."
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "Rated duty feedback did not outperform the training "
                    "baseline; the active model was not replaced."
                )
            )

        self.stdout.write(
            f"Rated duties: {result['rated_assignments']}"
        )
        self.stdout.write(
            f"Faculty: {result['rated_faculty']}"
        )
        self.stdout.write(
            f"Exam entries: {result['rated_exam_entries']}"
        )
        self.stdout.write(
            "Grouped CV MAE: "
            f"{result['mean_absolute_error']:.2f} "
            "(baseline "
            f"{result['baseline_mean_absolute_error']:.2f})"
        )
        if result["model_saved"]:
            self.stdout.write(f"Model file: {result['model_path']}")
