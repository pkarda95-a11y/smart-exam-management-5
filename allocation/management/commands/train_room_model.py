from django.core.management.base import BaseCommand, CommandError

from ml.room_ml import train_room_model


class Command(BaseCommand):
    help = "Train the room allocator from saved completed allocations."

    def handle(self, *args, **options):
        try:
            result = train_room_model()
        except (ValueError, OSError) as error:
            raise CommandError(str(error)) from error

        if result["model_saved"]:
            self.stdout.write(
                self.style.SUCCESS("Validated room model trained and saved.")
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "Room model did not outperform the random baseline; "
                    "it was not activated."
                )
            )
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
            "Top-room accuracy: "
            f"{result['top_room_accuracy']:.1%} "
            "(random baseline "
            f"{result['random_baseline_accuracy']:.1%})"
        )
        if result["model_saved"]:
            self.stdout.write(f"Model file: {result['model_path']}")
            self.stdout.write(
                self.style.WARNING(
                    "Validation uses existing history only; "
                    "performance may not generalize to new exam contexts."
                )
            )
        else:
            self.stdout.write(
                self.style.WARNING(
                    "Allocation will continue using deterministic "
                    "constraints until more diverse real history is available."
                )
            )
