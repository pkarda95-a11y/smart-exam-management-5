from django.core.management.base import BaseCommand, CommandError

from ml.room_ml import train_online_lab_model


class Command(BaseCommand):
    help = "Train the online lab allocator from completed online allocations."

    def handle(self, *args, **options):
        try:
            result = train_online_lab_model()
        except (ValueError, OSError) as error:
            raise CommandError(str(error)) from error

        if not result["model_saved"]:
            self.stdout.write(self.style.WARNING(
                "Online lab model did not outperform its random baseline; "
                "it was not activated."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                "Validated online lab model trained and saved."
            ))

        self.stdout.write(f"Training examples: {result['training_examples']}")
        self.stdout.write(
            f"Historical assignments: {result['historical_assignments']}"
        )
        self.stdout.write(
            "Grouped validation: "
            f"{result['validation_allocations']} allocations across "
            f"{result['validation_students']} held-out students"
        )
        self.stdout.write(
            "Top-lab accuracy: "
            f"{result['top_room_accuracy']:.1%} "
            "(random baseline "
            f"{result['random_baseline_accuracy']:.1%})"
        )
        if result["model_saved"]:
            self.stdout.write(f"Model file: {result['model_path']}")
