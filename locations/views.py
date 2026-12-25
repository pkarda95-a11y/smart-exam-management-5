from rest_framework import viewsets
from accounts.permissions import IsExamOperatorOrReadOnly

from .models import Campus, Block, Floor, Room
from .serializers import (
    CampusSerializer,
    BlockSerializer,
    FloorSerializer,
    RoomSerializer,
)


class CampusViewSet(viewsets.ModelViewSet):

    queryset = Campus.objects.all().order_by("campus_name")
    serializer_class = CampusSerializer
    permission_classes = [IsExamOperatorOrReadOnly]


class BlockViewSet(viewsets.ModelViewSet):

    queryset = Block.objects.select_related(
        "campus"
    ).all().order_by(
        "campus__campus_name",
        "block_name"
    )

    serializer_class = BlockSerializer
    permission_classes = [IsExamOperatorOrReadOnly]


class FloorViewSet(viewsets.ModelViewSet):

    queryset = Floor.objects.select_related(
        "block",
        "block__campus"
    ).all().order_by(
        "block__campus__campus_name",
        "block__block_name",
        "floor_number"
    )

    serializer_class = FloorSerializer
    permission_classes = [IsExamOperatorOrReadOnly]


class RoomViewSet(viewsets.ModelViewSet):

    queryset = Room.objects.select_related(
        "floor",
        "floor__block",
        "floor__block__campus"
    ).all().order_by(
        "floor__block__campus__campus_name",
        "floor__block__block_name",
        "floor__floor_number",
        "room_number"
    )

    serializer_class = RoomSerializer
    permission_classes = [IsExamOperatorOrReadOnly]

    def get_queryset(self):

        queryset = super().get_queryset()

        location_type = self.request.query_params.get(
            "location_type"
        )

        exam_mode = self.request.query_params.get(
            "exam_mode"
        )

        is_active = self.request.query_params.get(
            "is_active"
        )

        if location_type:
            queryset = queryset.filter(
                location_type=location_type
            )

        if exam_mode:
            queryset = queryset.filter(
                exam_mode__in=[
                    exam_mode,
                    "BOTH"
                ]
            )

        if is_active is not None:
            queryset = queryset.filter(
                is_active=is_active.lower() == "true"
            )

        return queryset