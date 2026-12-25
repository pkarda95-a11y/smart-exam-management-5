from io import BytesIO
import os
import re

import pandas as pd
from openpyxl import Workbook

from django.db import IntegrityError, transaction
from django.http import HttpResponse

from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from accounts.permissions import IsExamOperator

from .models import Block, Campus, Floor, Room


LOCATION_COLUMNS = [
    "Campus Name",
    "Block Name",
    "Floor Number",
    "Classroom Name",
    "Max Limit",
]

LOCATION_ALIASES = {
    re.sub(r"[^a-z0-9]", "", column.casefold()): column
    for column in LOCATION_COLUMNS
}
LOCATION_ALIASES["networkavailable"] = "Internet Available"
LOCATION_ALIASES["internetavailable"] = "Internet Available"
LOCATION_ALIASES.update({
    "campus": "Campus Name",
    "campusaddress": "Campus Address",
    "block": "Block Name",
    "blockcode": "Block Code",
    "floor": "Floor Number",
    "floorname": "Floor Name",
    "classroomname": "Room Name",
    "maxlimit": "Capacity",
    "maximumlimit": "Capacity",
    "capacity": "Capacity",
    "locationcode": "Location Code",
    "locationtype": "Location Type",
    "examtype": "Exam Mode",
    "exammode": "Exam Mode",
    "labnumber": "Room Number",
    "labname": "Room Name",
    "classroomlabname": "Room Name",
    "roomnumber": "Room Number",
    "roomname": "Room Name",
    "computers": "Computer Count",
    "powerbackup": "Power Backup Available",
    "powerbackupavailable": "Power Backup Available",
    "classroom": "Room Name",
    "classroomname": "Room Name",
    "room": "Room Name",
    "computercount": "Computer Count",
    "limit": "Capacity",
    "maximumstudents": "Capacity",
    "studentlimit": "Capacity",
    "networkavailable": "Internet Available",
    "internetavailable": "Internet Available",
    "powerbackupavailable": "Power Backup Available",
    "isexamroom": "Is Exam Room",
    "isactive": "Is Active",
})


class LocationExcelAPIView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsExamOperator]

    @staticmethod
    def can_import(user):
        return user.is_staff or user.is_superuser or UserProfile.objects.filter(
            user=user,
            is_active=True,
            role__in=[
                UserProfile.Role.ADMIN,
                UserProfile.Role.EXAM_COORDINATOR,
            ],
        ).exists()

    @staticmethod
    def clean(value):
        if value is None or pd.isna(value):
            return ""
        text = str(value).strip()
        return "" if text.casefold() in {"nan", "none", "null"} else text

    @staticmethod
    def parse_integer(value, label, row_number, *, default=None):
        text = LocationExcelAPIView.clean(value)
        if not text and default is not None:
            return default
        try:
            number = float(text)
        except (TypeError, ValueError) as error:
            raise ValueError(
                f"Row {row_number}: {label} must be a whole number."
            ) from error
        if not number.is_integer():
            raise ValueError(
                f"Row {row_number}: {label} must be a whole number."
            )
        return int(number)

    @staticmethod
    def parse_boolean(value, label, row_number, *, default):
        text = LocationExcelAPIView.clean(value).casefold()
        if not text:
            return default
        if text in {"yes", "true", "1", "y"}:
            return True
        if text in {"no", "false", "0", "n"}:
            return False
        raise ValueError(
            f"Row {row_number}: {label} must be Yes or No."
        )

    @staticmethod
    def column_map(columns):
        result = {}
        for column in columns:
            key = re.sub(r"[^a-z0-9]", "", str(column).casefold())
            canonical = LOCATION_ALIASES.get(key)
            if canonical and canonical not in result:
                result[canonical] = column
        return result

    def get(self, request):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Location Data"
        worksheet.append(LOCATION_COLUMNS)
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        for column in worksheet.columns:
            worksheet.column_dimensions[column[0].column_letter].width = min(
                max(len(str(cell.value or "")) for cell in column) + 2,
                28,
            )

        instructions = workbook.create_sheet("Instructions")
        instructions.append(["Location Excel template"])
        instructions.append([
            "Add classrooms in this workbook, one classroom per row. "
            "Fill Campus Name, Block Name, Floor Number, Classroom Name and "
            "Max Limit. Room Number is generated automatically."
        ])
        instructions.append([
            "Classroom Name identifies the location when you upload this "
            "workbook again. Max Limit is the maximum number of students "
            "for the classroom."
        ])
        instructions.append([
            "Leave no required fields blank. Save the completed workbook as "
            ".xlsx before uploading."
        ])
        instructions.column_dimensions["A"].width = 110

        output = BytesIO()
        workbook.save(output)
        response = HttpResponse(
            output.getvalue(),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            'attachment; filename="location_template.xlsx"'
        )
        return response

    def post(self, request):
        if not self.can_import(request.user):
            return Response(
                {"detail": "Only Admin or Exam Coordinator can import locations."},
                status=status.HTTP_403_FORBIDDEN,
            )

        uploaded_file = request.FILES.get("file")
        if uploaded_file is None:
            return Response(
                {"detail": "Upload an .xlsx file using the 'file' field."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if os.path.splitext(uploaded_file.name)[1].casefold() != ".xlsx":
            return Response(
                {"detail": "Only .xlsx Location workbooks are supported."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            worksheets = pd.read_excel(
                uploaded_file,
                dtype=object,
                sheet_name=None,
            )
        except (ImportError, OSError, ValueError, pd.errors.ParserError):
            return Response(
                {
                    "detail": (
                        "The file could not be read. Use the Location .xlsx "
                        "template and check that the workbook is valid."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        required_columns = {
            "Campus Name",
            "Block Name",
            "Floor Number",
            "Capacity",
        }
        dataframe = None
        matching_empty_sheet = False
        for worksheet in worksheets.values():
            columns = self.column_map(worksheet.columns)
            if (
                not required_columns.issubset(columns)
                or not {"Room Name", "Room Number"}.intersection(columns)
            ):
                continue

            if worksheet.empty:
                matching_empty_sheet = True
                continue
            worksheet = worksheet.replace(r"^\s*$", pd.NA, regex=True)
            worksheet = worksheet.dropna(how="all").fillna("")
            if worksheet.empty:
                matching_empty_sheet = True
                continue

            dataframe = worksheet
            break

        if dataframe is None:
            return Response(
                {
                    "detail": (
                        "No classroom data rows were found. The downloaded "
                        "template is blank: add one classroom per row starting "
                        "in row 2 of the Location Data sheet. Campus Name, "
                        "Block Name, Floor Number, Classroom Name, and Max "
                        "Limit are required. Save the completed .xlsx file "
                        "and upload it again. Room Number is generated "
                        "automatically."
                        if matching_empty_sheet or not worksheets
                        else (
                            "Classroom headers were not found. The template "
                            "must include "
                            "Campus Name, Block Name, Floor Number, "
                            "Classroom Name, and Max Limit columns."
                        )
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        columns = self.column_map(dataframe.columns)
        if (
            not required_columns.issubset(columns)
            or not {"Room Name", "Room Number"}.intersection(columns)
        ):
            return Response(
                {
                    "detail": (
                        "Template headers must include Campus Name, Block "
                        "Name, Floor Number, Classroom Name and Max Limit."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        lab_heading_sources = [
            column for column in dataframe.columns
            if re.sub(r"[^a-z0-9]", "", str(column).casefold())
            in {"labnumber", "labname"}
        ]
        prepared = []
        seen_rooms = set()
        seen_location_codes = set()
        generated_room_sequences = {}
        for index, row in dataframe.iterrows():
            row_number = index + 2
            values = {
                name: self.clean(row[source])
                for name, source in columns.items()
            }
            if not any(values.values()):
                continue

            for required in (
                "Campus Name",
                "Block Name",
            ):
                if not values.get(required):
                    return Response(
                        {"detail": f"Row {row_number}: {required} is required."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
            if not (values.get("Room Name") or values.get("Room Number")):
                return Response(
                    {
                        "detail": (
                            f"Row {row_number}: Classroom Name is required."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            try:
                floor_number = self.parse_integer(
                    values.get("Floor Number"),
                    "Floor Number",
                    row_number,
                )
                capacity = self.parse_integer(
                    values.get("Capacity"),
                    "Capacity",
                    row_number,
                )
                computer_count = self.parse_integer(
                    values.get("Computer Count"),
                    "Computer Count",
                    row_number,
                    default=0,
                )
                has_lab_row_values = any(
                    self.clean(row[column])
                    for column in lab_heading_sources
                )
                inferred_lab = (
                    has_lab_row_values or computer_count > 0
                )
                location_type = (
                    values.get("Location Type")
                    or ("LAB" if inferred_lab else "CLASSROOM")
                ).upper()
                exam_mode = (
                    values.get("Exam Mode")
                    or ("ONLINE" if location_type == "LAB" else "WRITTEN")
                ).upper()
                if location_type not in {"CLASSROOM", "LAB"}:
                    raise ValueError(
                        f"Row {row_number}: Location Type must be "
                        "CLASSROOM or LAB."
                    )
                if exam_mode not in {"WRITTEN", "ONLINE", "BOTH"}:
                    raise ValueError(
                        f"Row {row_number}: Exam Mode must be WRITTEN, "
                        "ONLINE or BOTH."
                    )
                internet_available = self.parse_boolean(
                    values.get("Internet Available"),
                    "Network Available",
                    row_number,
                    default=location_type == "LAB",
                )
                power_backup_available = self.parse_boolean(
                    values.get("Power Backup Available"),
                    "Power Backup Available",
                    row_number,
                    default=False,
                )
                is_exam_room = self.parse_boolean(
                    values.get("Is Exam Room"),
                    "Is Exam Room",
                    row_number,
                    default=True,
                )
                is_active = self.parse_boolean(
                    values.get("Is Active"),
                    "Is Active",
                    row_number,
                    default=True,
                )
            except ValueError as error:
                return Response(
                    {"detail": str(error)},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if capacity <= 0:
                return Response(
                    {"detail": f"Row {row_number}: Capacity must be greater than zero."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if computer_count < 0:
                return Response(
                    {"detail": f"Row {row_number}: Computer Count cannot be negative."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if location_type == "LAB":
                if computer_count <= 0 or not internet_available:
                    return Response(
                        {
                            "detail": (
                                f"Row {row_number}: A LAB needs at least one "
                                "computer and Network Available = Yes."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if computer_count > capacity:
                    return Response(
                        {
                            "detail": (
                                f"Row {row_number}: Computer Count cannot "
                                "exceed Capacity."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            supplied_room_number = values.get("Room Number", "")
            room_name = (
                values.get("Room Name")
                or supplied_room_number
            )
            generated_room_number = ""
            if (
                not supplied_room_number
                and not room_name
                and not values.get("Location Code")
            ):
                generated_key = (
                    values["Campus Name"].casefold(),
                    (
                        values.get("Block Code")
                        or values["Block Name"]
                    ).casefold(),
                    floor_number,
                )
                generated_room_sequences[generated_key] = (
                    generated_room_sequences.get(generated_key, 0) + 1
                )
                generated_room_number = (
                    f"AUTO-{generated_room_sequences[generated_key]:03d}"
                )
                room_name = (
                    f"Room {generated_room_sequences[generated_key]}"
                )
            room_key = (
                values["Campus Name"].casefold(),
                (
                    values.get("Block Code")
                    or values["Block Name"]
                ).casefold(),
                floor_number,
                (
                    supplied_room_number
                    or values.get("Location Code")
                    or room_name
                    or generated_room_number
                ).casefold(),
            )
            if room_key[-1] and room_key in seen_rooms:
                return Response(
                    {
                        "detail": (
                            f"Row {row_number}: This room is repeated in "
                            "the workbook."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if room_key[-1]:
                seen_rooms.add(room_key)

            location_code = values.get("Location Code", "")
            if location_code:
                code_key = location_code.casefold()
                if code_key in seen_location_codes:
                    return Response(
                        {
                            "detail": (
                                f"Row {row_number}: Location Code "
                                f"'{location_code}' is repeated."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                seen_location_codes.add(code_key)

            prepared.append({
                "row_number": row_number,
                "campus_name": values["Campus Name"],
                "campus_address": values.get("Campus Address", ""),
                "block_name": values["Block Name"],
                "block_code": (
                    values.get("Block Code") or values["Block Name"]
                ),
                "floor_number": floor_number,
                "floor_name": values.get("Floor Name", ""),
                "room_number": supplied_room_number or generated_room_number,
                "room_name": room_name,
                "location_code": location_code or None,
                "location_type": location_type,
                "exam_mode": exam_mode,
                "capacity": capacity,
                "computer_count": computer_count,
                "internet_available": internet_available,
                "power_backup_available": power_backup_available,
                "is_exam_room": is_exam_room,
                "is_active": is_active,
            })

        if not prepared:
            return Response(
                {
                    "detail": (
                        "No classroom data rows were found. Add at least one "
                        "completed row below the headers and upload the "
                        "workbook again."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        created = 0
        updated = 0
        try:
            with transaction.atomic():
                for item in prepared:
                    campus = Campus.objects.filter(
                        campus_name__iexact=item["campus_name"]
                    ).first()
                    if campus is None:
                        campus = Campus.objects.create(
                            campus_name=item["campus_name"],
                            address=item["campus_address"],
                            is_active=item["is_active"],
                        )
                    elif item["campus_address"]:
                        campus.address = item["campus_address"]
                        campus.is_active = item["is_active"]
                        campus.save(update_fields=["address", "is_active"])

                    block = Block.objects.filter(
                        campus=campus,
                        block_code__iexact=item["block_code"],
                    ).first()
                    if block is None:
                        block = Block.objects.create(
                            campus=campus,
                            block_name=item["block_name"],
                            block_code=item["block_code"],
                            is_active=item["is_active"],
                        )
                    else:
                        block.block_name = item["block_name"]
                        block.is_active = item["is_active"]
                        block.save(update_fields=["block_name", "is_active"])

                    floor = Floor.objects.filter(
                        block=block,
                        floor_number=item["floor_number"],
                    ).first()
                    if floor is None:
                        floor = Floor.objects.create(
                            block=block,
                            floor_number=item["floor_number"],
                            floor_name=item["floor_name"],
                            is_active=item["is_active"],
                        )
                    else:
                        floor.floor_name = item["floor_name"]
                        floor.is_active = item["is_active"]
                        floor.save(update_fields=["floor_name", "is_active"])

                    room = None
                    if item["location_code"]:
                        room = Room.objects.filter(
                            location_code__iexact=item["location_code"],
                        ).first()
                    if room is None and item["room_name"]:
                        room = Room.objects.filter(
                            floor=floor,
                            room_name__iexact=item["room_name"],
                        ).first()
                    if room is None and item["room_number"]:
                        room = Room.objects.filter(
                            floor=floor,
                            room_number__iexact=item["room_number"],
                        ).first()
                    was_created = room is None
                    if was_created:
                        room_number = item["room_number"]
                        if not room_number:
                            used_numbers = set(
                                Room.objects.filter(floor=floor)
                                .values_list("room_number", flat=True)
                            )
                            sequence = 1
                            while f"AUTO-{sequence:03d}" in used_numbers:
                                sequence += 1
                            room_number = f"AUTO-{sequence:03d}"
                        room = Room(floor=floor, room_number=room_number)
                    for field in (
                        "location_code",
                        "room_name",
                        "location_type",
                        "exam_mode",
                        "capacity",
                        "computer_count",
                        "internet_available",
                        "power_backup_available",
                        "is_exam_room",
                        "is_active",
                    ):
                        setattr(room, field, item[field])
                    room.save()
                    if was_created:
                        created += 1
                    else:
                        updated += 1
        except ValueError as error:
            return Response(
                {
                    "detail": (
                        "Location import failed; no workbook rows were saved. "
                        f"{error}"
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except IntegrityError:
            return Response(
                {
                    "detail": (
                        "Location import failed; no workbook rows were saved. "
                        "Check duplicate campus names, block codes, room "
                        "numbers and location codes."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "message": "Location Excel import completed.",
                "rooms_created": created,
                "rooms_updated": updated,
                "rows_processed": len(prepared),
            },
            status=status.HTTP_200_OK,
        )
