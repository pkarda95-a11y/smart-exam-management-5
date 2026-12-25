from datetime import datetime, time, timedelta

from rest_framework import serializers

from .models import (
    ExamSession,
    ExamTimetableEntry,
    ExamRoomAllocation,
    ExamDuty,
)

MAX_STUDENTS_PER_CLASSROOM = 30


def calculate_student_reporting_time(start_time):
    if isinstance(start_time, str):
        start_time = time.fromisoformat(start_time)
    return (
        datetime.combine(datetime.min.date(), start_time)
        - timedelta(minutes=30)
    ).time()


class ExamSessionSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExamSession
        fields = [
            "id",
            "session_name",
            "academic_year",
            "start_date",
            "end_date",
            "is_active",
        ]

    def validate(self, attrs):
        start_date = attrs.get(
            "start_date",
            getattr(self.instance, "start_date", None)
        )
        end_date = attrs.get(
            "end_date",
            getattr(self.instance, "end_date", None)
        )

        if start_date and end_date and end_date < start_date:
            raise serializers.ValidationError({
                "end_date": "End date cannot be before start date."
            })

        return attrs


class ExamTimetableEntrySerializer(serializers.ModelSerializer):
    student_reporting_time = serializers.SerializerMethodField()
    subject_code = serializers.CharField(
        source="subject.subject_code",
        read_only=True
    )

    subject_name = serializers.CharField(
        source="subject.subject_name",
        read_only=True
    )
    subject_department = serializers.IntegerField(
        source="subject.department_id",
        read_only=True,
    )
    subject_semester = serializers.IntegerField(
        source="subject.semester_id",
        read_only=True,
    )

    session_name = serializers.CharField(
        source="exam_session.session_name",
        read_only=True
    )

    class Meta:
        model = ExamTimetableEntry
        fields = [
            "id",
            "exam_session",
            "session_name",
            "subject",
            "subject_code",
            "subject_name",
            "subject_department",
            "subject_semester",
            "exam_date",
            "start_time",
            "end_time",
            "reporting_time",
            "student_reporting_time",
            "faculty_reporting_time",
            "exam_type",
            "exam_mode",
            "reliever_required",
        ]

    def validate(self, attrs):
        exam_session = attrs.get(
            "exam_session",
            getattr(self.instance, "exam_session", None)
        )

        exam_date = attrs.get(
            "exam_date",
            getattr(self.instance, "exam_date", None)
        )

        start_time = attrs.get(
            "start_time",
            getattr(self.instance, "start_time", None)
        )

        end_time = attrs.get(
            "end_time",
            getattr(self.instance, "end_time", None)
        )
        exam_mode = attrs.get(
            "exam_mode",
            getattr(self.instance, "exam_mode", "WRITTEN"),
        )
        reliever_required = attrs.get(
            "reliever_required",
            getattr(self.instance, "reliever_required", None),
        )

        if start_time and end_time and end_time <= start_time:
            raise serializers.ValidationError({
                "end_time": "End time must be after start time."
            })

        if exam_mode == "ONLINE" and reliever_required is None:
            raise serializers.ValidationError({
                "reliever_required": (
                    "Choose whether an online exam needs a reliever."
                )
            })

        moving_exam_date = (
            self.instance is not None
            and "exam_date" in attrs
            and exam_date != self.instance.exam_date
            and exam_session.pk == self.instance.exam_session_id
        )
        if exam_session and exam_date and not moving_exam_date:
            if exam_date < exam_session.start_date:
                raise serializers.ValidationError({
                    "exam_date": "Exam date cannot be before session start date."
                })

            if exam_date > exam_session.end_date:
                raise serializers.ValidationError({
                    "exam_date": "Exam date cannot be after session end date."
                })

        return attrs

    def get_student_reporting_time(self, instance):
        return calculate_student_reporting_time(instance.start_time)


class ExamRoomAllocationSerializer(serializers.ModelSerializer):
    room_number = serializers.CharField(
        source="room.room_number",
        read_only=True
    )

    location_code = serializers.CharField(
        source="room.location_code",
        read_only=True
    )
    room_name = serializers.CharField(
        source="room.room_name",
        read_only=True,
    )
    room_capacity = serializers.IntegerField(
        source="room.capacity",
        read_only=True,
    )
    computer_count = serializers.IntegerField(
        source="room.computer_count",
        read_only=True,
    )
    location_type = serializers.CharField(
        source="room.location_type",
        read_only=True,
    )
    campus_name = serializers.CharField(
        source="room.floor.block.campus.campus_name",
        read_only=True,
    )
    block_name = serializers.CharField(
        source="room.floor.block.block_name",
        read_only=True,
    )
    floor_number = serializers.IntegerField(
        source="room.floor.floor_number",
        read_only=True,
    )

    class Meta:
        model = ExamRoomAllocation
        fields = [
            "id",
            "timetable_entry",
            "room",
            "room_number",
            "room_name",
            "location_code",
            "room_capacity",
            "computer_count",
            "location_type",
            "campus_name",
            "block_name",
            "floor_number",
            "student_count",
            "created_at",
        ]

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if instance.timetable_entry.exam_mode == "ONLINE":
            data["student_count"] = min(
                int(instance.room.capacity or 0),
                int(instance.room.computer_count or 0),
            )
        return data

    def validate(self, attrs):
        room = attrs.get(
            "room",
            getattr(self.instance, "room", None)
        )

        student_count = attrs.get(
            "student_count",
            getattr(self.instance, "student_count", 0)
        )
        timetable_entry = attrs.get(
            "timetable_entry",
            getattr(self.instance, "timetable_entry", None),
        )

        if student_count <= 0:
            raise serializers.ValidationError({
                "student_count": "Student count must be greater than zero."
            })

        if room and timetable_entry and timetable_entry.exam_mode == "ONLINE":
            if (
                not room.is_active
                or not room.is_exam_room
                or room.location_type != "LAB"
                or room.exam_mode not in ("ONLINE", "BOTH")
                or not room.internet_available
                or room.computer_count <= 0
            ):
                raise serializers.ValidationError({
                    "room": (
                        "Online exams require an active exam lab with "
                        "computers and internet access."
                    )
                })
            room_capacity = min(room.capacity, room.computer_count)
        elif room and timetable_entry:
            if (
                not room.is_active
                or not room.is_exam_room
                or room.location_type != "CLASSROOM"
                or room.exam_mode not in ("WRITTEN", "BOTH")
            ):
                raise serializers.ValidationError({
                    "room": (
                        "Written exams require an active classroom "
                        "configured for written exams."
                    )
                })
            room_capacity = min(
                int(room.capacity or 0),
                MAX_STUDENTS_PER_CLASSROOM,
            )
        else:
            room_capacity = room.capacity if room else None

        if room and student_count > room_capacity:
            raise serializers.ValidationError({
                "student_count": "Student count cannot exceed this room's usable capacity."
            })

        if timetable_entry and room:
            duplicate = ExamRoomAllocation.objects.filter(
                timetable_entry=timetable_entry,
                room=room,
            ).exclude(
                pk=getattr(self.instance, "pk", None)
            ).exists()
            if duplicate:
                raise serializers.ValidationError({
                    "room": "This room is already assigned to the selected exam."
                })

        return attrs


class ExamDutySerializer(serializers.ModelSerializer):
    faculty_name = serializers.SerializerMethodField()

    room_number = serializers.CharField(
        source="room.room_number",
        read_only=True
    )

    class Meta:
        model = ExamDuty
        fields = [
            "id",
            "timetable_entry",
            "faculty",
            "faculty_name",
            "room",
            "room_number",
            "duty_type",
            "created_at",
        ]

    def get_faculty_name(self, obj):
        return (
            f"{obj.faculty.first_name} "
            f"{obj.faculty.last_name}"
        ).strip()