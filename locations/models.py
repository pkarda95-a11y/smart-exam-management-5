from django.db import models


class Campus(models.Model):
    campus_name = models.CharField(
        max_length=100,
        unique=True
    )

    address = models.TextField(
        blank=True
    )

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        null=True,
        blank=True
    )

    updated_at = models.DateTimeField(
        null=True,
        blank=True
    )

    def __str__(self):
        return self.campus_name


class Block(models.Model):
    campus = models.ForeignKey(
        Campus,
        on_delete=models.CASCADE,
        related_name="blocks"
    )

    block_name = models.CharField(
        max_length=100
    )

    block_code = models.CharField(
        max_length=30,
        default="BLOCK"
    )

    is_active = models.BooleanField(
        default=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["campus", "block_code"],
                name="unique_block_code_per_campus"
            )
        ]

    def __str__(self):
        return f"{self.campus.campus_name} - {self.block_name}"


class Floor(models.Model):
    block = models.ForeignKey(
        Block,
        on_delete=models.CASCADE,
        related_name="floors"
    )

    floor_number = models.IntegerField()

    floor_name = models.CharField(
        max_length=50,
        blank=True
    )

    is_active = models.BooleanField(
        default=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["block", "floor_number"],
                name="unique_floor_per_block"
            )
        ]

    def __str__(self):
        return f"{self.block.block_name} - Floor {self.floor_number}"


class Room(models.Model):

    LOCATION_TYPE_CHOICES = [
        ("CLASSROOM", "Classroom"),
        ("LAB", "Computer Lab"),
    ]

    EXAM_MODE_CHOICES = [
        ("WRITTEN", "Written Exam"),
        ("ONLINE", "Online Exam"),
        ("BOTH", "Written + Online"),
    ]

    floor = models.ForeignKey(
        Floor,
        on_delete=models.CASCADE,
        related_name="rooms"
    )

    location_code = models.CharField(
        max_length=50,
        unique=True,
        null=True,
        blank=True
    )

    room_number = models.CharField(
        max_length=30
    )

    room_name = models.CharField(
        max_length=100,
        blank=True
    )

    location_type = models.CharField(
        max_length=20,
        choices=LOCATION_TYPE_CHOICES,
        default="CLASSROOM"
    )

    exam_mode = models.CharField(
        max_length=20,
        choices=EXAM_MODE_CHOICES,
        default="WRITTEN"
    )

    capacity = models.PositiveIntegerField(
        default=0
    )

    computer_count = models.PositiveIntegerField(
        default=0
    )

    internet_available = models.BooleanField(
        default=False
    )

    power_backup_available = models.BooleanField(
        default=False
    )

    is_exam_room = models.BooleanField(
        default=True
    )

    is_active = models.BooleanField(
        default=True
    )

    created_at = models.DateTimeField(
        null=True,
        blank=True
    )

    updated_at = models.DateTimeField(
        null=True,
        blank=True
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["floor", "room_number"],
                name="unique_room_per_floor"
            )
        ]

    def save(self, *args, **kwargs):

        if self.location_type == "LAB":

            if self.computer_count <= 0:
                raise ValueError(
                    "Computer Lab must have at least one computer."
                )

            if not self.internet_available:
                raise ValueError(
                    "Computer Lab must have internet access."
                )

            if self.exam_mode == "WRITTEN":
                self.exam_mode = "ONLINE"

        else:
            self.computer_count = 0
            self.internet_available = False

        super().save(*args, **kwargs)

    def __str__(self):
        return (
            f"{self.location_code or ''} - "
            f"{self.room_name or self.room_number}"
        )