from rest_framework import serializers

from .models import AllocationRun, StudentSeatAllocation


class AllocationRunSerializer(serializers.ModelSerializer):
    session_name = serializers.CharField(
        source="timetable_entry.exam_session.session_name",
        read_only=True,
    )
    academic_year = serializers.CharField(
        source="timetable_entry.exam_session.academic_year",
        read_only=True,
    )
    timetable_subject = serializers.CharField(
        source="timetable_entry.subject.subject_name",
        read_only=True
    )

    exam_date = serializers.DateField(
        source="timetable_entry.exam_date",
        read_only=True
    )

    start_time = serializers.TimeField(
        source="timetable_entry.start_time",
        read_only=True
    )

    end_time = serializers.TimeField(
        source="timetable_entry.end_time",
        read_only=True
    )
    exam_mode = serializers.CharField(
        source="timetable_entry.exam_mode",
        read_only=True,
    )
    reliever_required = serializers.BooleanField(
        source="timetable_entry.reliever_required",
        read_only=True,
        allow_null=True,
    )

    class Meta:
        model = AllocationRun
        fields = [
            "id",
            "name",
            "timetable_entry",
            "session_name",
            "academic_year",
            "timetable_subject",
            "exam_date",
            "start_time",
            "end_time",
            "exam_mode",
            "reliever_required",
            "algorithm",
            "seat_layout",
            "status",
            "created_at",
            "completed_at",
        ]
        read_only_fields = [
            "status",
            "created_at",
            "completed_at",
        ]


class StudentSeatAllocationSerializer(serializers.ModelSerializer):
    student_name = serializers.SerializerMethodField()
    department_name = serializers.CharField(
        source="student.department.department_name",
        read_only=True,
    )

    enrollment_number = serializers.CharField(
        source="student.enrollment_number",
        read_only=True
    )

    room_number = serializers.CharField(
        source="room.room_number",
        read_only=True
    )
    room_name = serializers.CharField(
        source="room.room_name",
        read_only=True,
    )

    location_code = serializers.CharField(
        source="room.location_code",
        read_only=True
    )

    block_name = serializers.CharField(
        source="room.floor.block.block_name",
        read_only=True
    )

    floor_number = serializers.IntegerField(
        source="room.floor.floor_number",
        read_only=True
    )

    campus_name = serializers.CharField(
        source="room.floor.block.campus.campus_name",
        read_only=True
    )
    location_type = serializers.CharField(
        source="room.location_type",
        read_only=True,
    )
    max_students = serializers.SerializerMethodField()
    exam_student_limit = serializers.SerializerMethodField()
    exam_mode = serializers.CharField(
        source="allocation_run.timetable_entry.exam_mode",
        read_only=True,
    )
    reliever_required = serializers.BooleanField(
        source="allocation_run.timetable_entry.reliever_required",
        read_only=True,
        allow_null=True,
    )
    timetable_entry = serializers.IntegerField(
        source="allocation_run.timetable_entry_id",
        read_only=True,
    )
    exam_subject = serializers.CharField(
        source="allocation_run.timetable_entry.subject.subject_name",
        read_only=True,
    )
    exam_subject_code = serializers.CharField(
        source="allocation_run.timetable_entry.subject.subject_code",
        read_only=True,
    )
    session_name = serializers.CharField(
        source="allocation_run.timetable_entry.exam_session.session_name",
        read_only=True,
    )
    exam_date = serializers.DateField(
        source="allocation_run.timetable_entry.exam_date",
        read_only=True,
    )
    exam_start_time = serializers.TimeField(
        source="allocation_run.timetable_entry.start_time",
        read_only=True,
    )
    allocation_status = serializers.CharField(
        source="allocation_run.status",
        read_only=True,
    )

    class Meta:
        model = StudentSeatAllocation
        fields = [
            "id",
            "allocation_run",
            "student",
            "student_name",
            "department_name",
            "enrollment_number",
            "official_seat_number",
            "room",
            "room_number",
            "room_name",
            "location_code",
            "block_name",
            "floor_number",
            "campus_name",
            "location_type",
            "max_students",
            "exam_student_limit",
            "exam_mode",
            "reliever_required",
            "timetable_entry",
            "exam_subject",
            "exam_subject_code",
            "session_name",
            "exam_date",
            "exam_start_time",
            "allocation_status",
            "seat_number",
            "created_at",
        ]
        read_only_fields = [
            "created_at",
        ]

    def get_student_name(self, obj):
        return (
            f"{obj.student.first_name} "
            f"{obj.student.last_name}"
        ).strip()

    def get_max_students(self, obj):
        if obj.room.location_type == "LAB":
            return min(
                int(obj.room.capacity or 0),
                int(obj.room.computer_count or 0),
            )
        return int(obj.room.capacity or 0)

    def get_exam_student_limit(self, obj):
        timetable_entry = obj.allocation_run.timetable_entry
        if timetable_entry.exam_mode != "ONLINE":
            return None
        return min(
            int(obj.room.capacity or 0),
            int(obj.room.computer_count or 0),
        )

    def validate(self, attrs):
        allocation_run = attrs.get(
            "allocation_run",
            getattr(self.instance, "allocation_run", None)
        )

        student = attrs.get(
            "student",
            getattr(self.instance, "student", None)
        )

        room = attrs.get(
            "room",
            getattr(self.instance, "room", None)
        )

        seat_number = attrs.get(
            "seat_number",
            getattr(self.instance, "seat_number", None)
        )

        if allocation_run and allocation_run.status == "COMPLETED":
            raise serializers.ValidationError({
                "allocation_run":
                    "Completed allocation cannot be modified."
            })

        if allocation_run and student:
            exists = StudentSeatAllocation.objects.filter(
                allocation_run=allocation_run,
                student=student,
            ).exclude(
                pk=getattr(self.instance, "pk", None)
            ).exists()

            if exists:
                raise serializers.ValidationError({
                    "student":
                        "This student is already allocated in this run."
                })

        if allocation_run and room and seat_number:
            exists = StudentSeatAllocation.objects.filter(
                allocation_run=allocation_run,
                room=room,
                seat_number=seat_number,
            ).exclude(
                pk=getattr(self.instance, "pk", None)
            ).exists()

            if exists:
                raise serializers.ValidationError({
                    "seat_number":
                        "This seat is already occupied in this room."
                })

        return attrs