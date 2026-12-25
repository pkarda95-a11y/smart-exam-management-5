from django.contrib import admin

from .models import Campus, Block, Floor, Room


@admin.register(Campus)
class CampusAdmin(admin.ModelAdmin):
    list_display = (
        "campus_name",
        "address",
        "is_active",
        "created_at",
        "updated_at",
    )

    list_filter = (
        "is_active",
    )

    search_fields = (
        "campus_name",
        "address",
    )


@admin.register(Block)
class BlockAdmin(admin.ModelAdmin):
    list_display = (
        "block_name",
        "block_code",
        "campus",
        "is_active",
    )

    list_filter = (
        "campus",
        "is_active",
    )

    search_fields = (
        "block_name",
        "block_code",
        "campus__campus_name",
    )


@admin.register(Floor)
class FloorAdmin(admin.ModelAdmin):
    list_display = (
        "floor_number",
        "floor_name",
        "block",
        "is_active",
    )

    list_filter = (
        "block",
        "is_active",
    )

    search_fields = (
        "floor_name",
        "block__block_name",
        "block__campus__campus_name",
    )


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = (
        "room_number",
        "room_name",
        "location_code",
        "floor",
        "location_type",
        "exam_mode",
        "capacity",
        "computer_count",
        "internet_available",
        "is_exam_room",
        "is_active",
    )

    list_filter = (
        "location_type",
        "exam_mode",
        "internet_available",
        "power_backup_available",
        "is_exam_room",
        "is_active",
    )

    search_fields = (
        "room_number",
        "room_name",
        "location_code",
        "floor__floor_name",
        "floor__block__block_name",
        "floor__block__campus__campus_name",
    )