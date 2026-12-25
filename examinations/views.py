from django.db import transaction
from django.db.models import Max, Min
from django.utils import timezone
from rest_framework import serializers, viewsets
from accounts.permissions import (
    IsExamManagementReadOnly,
    IsExamOperatorOrReadOnly,
)

from .models import (
    ExamSession,
    ExamTimetableEntry,
    ExamRoomAllocation,
    ExamDuty,
)

from .serializers import (
    ExamSessionSerializer,
    ExamTimetableEntrySerializer,
    ExamRoomAllocationSerializer,
    ExamDutySerializer,
)


class ExamSessionViewSet(viewsets.ModelViewSet):
    queryset = ExamSession.objects.all().order_by("-start_date")
    serializer_class = ExamSessionSerializer
    permission_classes = [IsExamOperatorOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()

        academic_year = self.request.query_params.get("academic_year")
        is_active = self.request.query_params.get("is_active")

        if academic_year:
            queryset = queryset.filter(
                academic_year=academic_year
            )

        if is_active is not None:
            queryset = queryset.filter(
                is_active=is_active.lower() == "true"
            )

        return queryset


class ExamTimetableEntryViewSet(viewsets.ModelViewSet):
    queryset = (
        ExamTimetableEntry.objects
        .select_related("exam_session", "subject")
        .all()
        .order_by("exam_date", "start_time")
    )

    serializer_class = ExamTimetableEntrySerializer
    permission_classes = [IsExamOperatorOrReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()

        exam_session = self.request.query_params.get("exam_session")
        subject = self.request.query_params.get("subject")
        exam_date = self.request.query_params.get("exam_date")
        exam_type = self.request.query_params.get("exam_type")
        department = self.request.query_params.get("department")
        semester = self.request.query_params.get("semester")

        if exam_session:
            queryset = queryset.filter(
                exam_session_id=exam_session
            )

        if subject:
            queryset = queryset.filter(
                subject_id=subject
            )

        if exam_date:
            queryset = queryset.filter(
                exam_date=exam_date
            )

        if exam_type:
            queryset = queryset.filter(
                exam_type=exam_type
            )

        if department and department.isdigit():
            queryset = queryset.filter(
                subject__department_id=department
            )

        if semester and semester.isdigit():
            queryset = queryset.filter(
                subject__semester_id=semester
            )

        return queryset

    def perform_update(self, serializer):
        with transaction.atomic():
            timetable_entry = (
                ExamTimetableEntry.objects.select_for_update()
                .get(pk=serializer.instance.pk)
            )
            new_exam_date = serializer.validated_data.get(
                "exam_date",
                timetable_entry.exam_date,
            )

            if new_exam_date != timetable_entry.exam_date:
                if new_exam_date < timezone.localdate():
                    raise serializers.ValidationError({
                        "exam_date": (
                            "Past dates are not allowed. Choose today or a "
                            "future date."
                        )
                    })

                from allocation.models import StudentSeatAllocation

                has_other_allocated_exam = (
                    StudentSeatAllocation.objects.filter(
                        allocation_run__timetable_entry__exam_date=(
                            new_exam_date
                        ),
                    )
                    .exclude(
                        allocation_run__timetable_entry=timetable_entry,
                    )
                    .exists()
                )

                if has_other_allocated_exam:
                    raise serializers.ValidationError({
                        "exam_date": (
                            "An exam already has seat allocations on this date. "
                            "Please choose another date."
                        )
                    })

            serializer.save()

            if new_exam_date != timetable_entry.exam_date:
                session_dates = ExamTimetableEntry.objects.filter(
                    exam_session_id=timetable_entry.exam_session_id,
                ).aggregate(
                    start_date=Min("exam_date"),
                    end_date=Max("exam_date"),
                )
                ExamSession.objects.filter(
                    pk=timetable_entry.exam_session_id,
                ).update(
                    start_date=session_dates["start_date"],
                    end_date=session_dates["end_date"],
                )


class ExamRoomAllocationViewSet(viewsets.ModelViewSet):
    queryset = (
        ExamRoomAllocation.objects
        .select_related(
            "timetable_entry",
            "room",
            "room__floor",
            "room__floor__block",
            "room__floor__block__campus",
        )
        .all()
        .order_by(
            "timetable_entry__exam_date",
            "room__room_number",
        )
    )

    serializer_class = ExamRoomAllocationSerializer
    permission_classes = [IsExamManagementReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()

        timetable_entry = self.request.query_params.get(
            "timetable_entry"
        )

        room = self.request.query_params.get("room")

        if timetable_entry:
            queryset = queryset.filter(
                timetable_entry_id=timetable_entry
            )

        if room:
            queryset = queryset.filter(
                room_id=room
            )

        return queryset


class ExamDutyViewSet(viewsets.ModelViewSet):
    queryset = (
        ExamDuty.objects
        .select_related(
            "timetable_entry",
            "faculty",
            "room",
        )
        .all()
        .order_by(
            "timetable_entry__exam_date",
            "timetable_entry__start_time",
        )
    )

    serializer_class = ExamDutySerializer
    permission_classes = [IsExamManagementReadOnly]

    def get_queryset(self):
        queryset = super().get_queryset()

        timetable_entry = self.request.query_params.get(
            "timetable_entry"
        )

        faculty = self.request.query_params.get("faculty")

        room = self.request.query_params.get("room")

        duty_type = self.request.query_params.get("duty_type")

        if timetable_entry:
            queryset = queryset.filter(
                timetable_entry_id=timetable_entry
            )

        if faculty:
            queryset = queryset.filter(
                faculty_id=faculty
            )

        if room:
            queryset = queryset.filter(
                room_id=room
            )

        if duty_type:
            queryset = queryset.filter(
                duty_type=duty_type
            )

        return queryset