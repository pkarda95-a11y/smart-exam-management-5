from django.core.management.base import BaseCommand

from ml.room_ml import train_synthetic_room_prototype


class Command(BaseCommand):
    requires_system_checks = []

    help = (
        "Train a clearly labeled synthetic classroom prototype. "
        "It is never used for live student allocation."
    )

    def handle(self, *args, **options):
        result = train_synthetic_room_prototype()
        self.stdout.write(self.style.SUCCESS(
            "Synthetic classroom prototype trained and saved."
        ))
        self.stdout.write(
            f"Simulated exams: {result['synthetic_exams']}"
        )
        self.stdout.write(
            f"Simulated students: {result['synthetic_students']}"
        )
        self.stdout.write(
            f"Training examples: {result['training_examples']}"
        )
        self.stdout.write(
            "Grouped validation top-room accuracy: "
            f"{result['top_room_accuracy']:.1%} "
            "(random baseline "
            f"{result['random_baseline_accuracy']:.1%})"
        )
        self.stdout.write(f"Prototype artifact: {result['model_path']}")
        self.stdout.write(self.style.WARNING(
            "Synthetic prototype only. Its validation score does not "
            "represent real exam performance and is not used for live "
            "allocations."
        ))
