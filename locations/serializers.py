from rest_framework import serializers

from .models import Campus, Block, Floor, Room


class CampusSerializer(serializers.ModelSerializer):

    class Meta:
        model = Campus
        fields = "__all__"


class BlockSerializer(serializers.ModelSerializer):

    campus_name = serializers.CharField(
        source="campus.campus_name",
        read_only=True
    )

    class Meta:
        model = Block
        fields = [
            "id",
            "campus",
            "campus_name",
            "block_name",
            "block_code",
            "is_active",
        ]


class FloorSerializer(serializers.ModelSerializer):

    block_name = serializers.CharField(
        source="block.block_name",
        read_only=True
    )

    class Meta:
        model = Floor
        fields = [
            "id",
            "block",
            "block_name",
            "floor_number",
            "floor_name",
            "is_active",
        ]


class RoomSerializer(serializers.ModelSerializer):

    campus_name = serializers.CharField(
        source="floor.block.campus.campus_name",
        read_only=True
    )

    block_name = serializers.CharField(
        source="floor.block.block_name",
        read_only=True
    )

    floor_number = serializers.IntegerField(
        source="floor.floor_number",
        read_only=True
    )

    class Meta:
        model = Room

        fields = [
            "id",
            "floor",
            "campus_name",
            "block_name",
            "floor_number",
            "location_code",
            "room_number",
            "room_name",
            "location_type",
            "exam_mode",
            "capacity",
            "computer_count",
            "internet_available",
            "power_backup_available",
            "is_exam_room",
            "is_active",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):

        location_type = attrs.get(
            "location_type",
            getattr(
                self.instance,
                "location_type",
                "CLASSROOM"
            )
        )

        computer_count = attrs.get(
            "computer_count",
            getattr(
                self.instance,
                "computer_count",
                0
            )
        )

        internet_available = attrs.get(
            "internet_available",
            getattr(
                self.instance,
                "internet_available",
                False
            )
        )

        capacity = attrs.get(
            "capacity",
            getattr(
                self.instance,
                "capacity",
                0
            )
        )

        if capacity <= 0:
            raise serializers.ValidationError({
                "capacity":
                    "Capacity must be greater than zero."
            })

        if location_type == "LAB":

            if computer_count <= 0:
                raise serializers.ValidationError({
                    "computer_count":
                        "Lab must have at least one computer."
                })

            if not internet_available:
                raise serializers.ValidationError({
                    "internet_available":
                        "Internet must be available for a computer lab."
                })

            if computer_count > capacity:
                raise serializers.ValidationError({
                    "computer_count":
                        "Computer count cannot exceed lab capacity."
                })

        return attrs