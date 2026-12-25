
import os
import re
import hashlib
from io import BytesIO

import pandas as pd
from openpyxl import Workbook

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse

from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from accounts.permissions import IsExamOperator
from faculty.account_service import create_faculty_login
from faculty.models import Faculty
from students.models import Department


User = get_user_model()


class FacultyExcelImportAPIView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsExamOperator]

    def can_import(self, user):
        if user.is_staff or user.is_superuser:
            return True

        return UserProfile.objects.filter(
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

        value = str(value).strip()

        if value.lower() in {"nan", "none", "null"}:
            return ""

        if re.fullmatch(r"\d+\.0", value):
            value = value[:-2]

        return value

    @staticmethod
    def normalize_column(value):
        return re.sub(
            r"[^a-z0-9]",
            "",
            str(value).strip().lower(),
        )

    @staticmethod
    def get_department(value):
        value = value.strip()

        matches = Department.objects.filter(
            is_active=True,
        ).filter(
            Q(department_code__iexact=value)
            | Q(department_name__iexact=value)
        ).distinct()

        if matches.count() > 1:
            raise ValidationError({
                "department": f"Department '{value}' is ambiguous."
            })

        if not matches.exists():
            code_and_name = re.match(
                r"^([A-Za-z0-9_-]{1,20})\s*[-:]\s*(.+)$",
                value,
            )
            department_code = (
                code_and_name.group(1).upper()
                if code_and_name
                else re.sub(r"[^A-Za-z0-9]", "", value).upper()[:20]
            )
            department_name = (
                code_and_name.group(2).strip()
                if code_and_name
                else value
            )
            return Department.objects.create(
                department_code=department_code,
                department_name=department_name,
            )

        return matches.first()

    @staticmethod
    def link_existing_login(faculty, username):
        username = (username or "").strip()

        if not username:
            return False

        already_linked = faculty.user_id is not None
        if faculty.user_id and (
            faculty.user.username.casefold() != username.casefold()
        ):
            raise ValidationError({
                "username": (
                    "This faculty record is already linked to a different "
                    "login. The existing link was not changed."
                )
            })

        user = faculty.user if faculty.user_id else (
            User.objects.filter(username__iexact=username).first()
        )

        if user is None:
            return False

        if User.objects.filter(username__iexact=username).count() != 1:
            raise ValidationError({
                "username": f"Username '{username}' is not unique."
            })

        profile = UserProfile.objects.filter(user=user).first()
        if profile is None or profile.role not in {
            UserProfile.Role.FACULTY,
            UserProfile.Role.RELIEVER,
        }:
            raise ValidationError({
                "username": (
                    "The account must have a Faculty or Reliever profile."
                )
            })

        if Faculty.objects.filter(user=user).exclude(
            pk=faculty.pk
        ).exists():
            raise ValidationError({
                "username": (
                    "This login is already linked to another faculty record."
                )
            })

        fields_to_update = []
        if not user.is_active:
            user.is_active = True
            fields_to_update.append("is_active")
        if fields_to_update:
            user.save(update_fields=fields_to_update)

        if not profile.is_active:
            profile.is_active = True
            profile.save(update_fields=["is_active"])

        if faculty.user_id is None:
            faculty.user = user
            faculty.save(update_fields=["user"])

        return "already_linked" if already_linked else "linked"

    @staticmethod
    def deactivate_linked_login(faculty):
        if not faculty.user_id:
            return

        user = faculty.user

        if user.is_active:
            user.is_active = False
            user.save(update_fields=["is_active"])

        profile = UserProfile.objects.filter(user=user).first()

        if profile and profile.is_active:
            profile.is_active = False
            profile.save(update_fields=["is_active"])

    def get(self, request):
        if not self.can_import(request.user):
            return Response(
                {"detail": "Only Admin or Exam Coordinator can download templates."},
                status=status.HTTP_403_FORBIDDEN,
            )

        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Faculty"
        worksheet.append([
            "Name",
            "Dept",
            "Username",
            "Password",
            "Employee ID",
            "Email",
            "Mobile",
            "Designation",
        ])
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        instructions = workbook.create_sheet("Instructions")
        instructions.append(["Faculty import template"])
        instructions.append([
            "Required: Name and Dept. Add Username and Password to create "
            "a new faculty login or link an existing Faculty login."
        ])
        instructions.append([
            "Employee ID is optional. If omitted, the system creates a stable "
            "internal ID using the faculty identity."
        ])
        instructions.append([
            "Department is matched to or created from the Dept value imported "
            "with students."
        ])
        instructions.append([
            "For a new login, use a unique username and a password with at "
            "least 8 characters. Existing login passwords are never changed."
        ])
        instructions.append([
            "Keep this file private and delete it securely after import."
        ])
        instructions.append(["Email, Mobile and Designation are optional."])
        instructions.column_dimensions["A"].width = 105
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
            'attachment; filename="faculty_import_template.xlsx"'
        )
        return response

    def post(self, request):
        if not self.can_import(request.user):
            return Response(
                {
                    "detail": (
                        "Only Admin or Exam Coordinator can import faculty."
                    )
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        uploaded_file = request.FILES.get("file")

        if uploaded_file is None:
            return Response(
                {
                    "detail": (
                        "Upload an Excel or CSV file using the 'file' field."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        extension = os.path.splitext(uploaded_file.name)[1].lower()

        if extension not in {".xlsx", ".xls", ".csv"}:
            return Response(
                {"detail": "Only .xlsx, .xls, or .csv files are supported."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            if extension == ".csv":
                dataframe = pd.read_csv(
                    uploaded_file,
                    dtype=str,
                    keep_default_na=False,
                )
            else:
                dataframe = pd.read_excel(
                    uploaded_file,
                    dtype=str,
                )
        except Exception:
            return Response(
                {
                    "detail": (
                        "The file could not be read. Check that it is a valid "
                        "Excel or CSV file."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if dataframe.empty:
            return Response(
                {
                    "detail": (
                        "No faculty data rows were found. Add at least one "
                        "faculty row below the header row. Name and Dept are "
                        "required; then save the file and upload it again."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        aliases = {
            "employeeid": "employee_id",
            "facultyid": "employee_id",
            "staffid": "employee_id",
            "employeecode": "employee_id",
            "firstname": "first_name",
            "facultyfirstname": "first_name",
            "lastname": "last_name",
            "facultylastname": "last_name",
            "name": "full_name",
            "fullname": "full_name",
            "facultyname": "full_name",
            "staffname": "full_name",
            "department": "department",
            "departmentname": "department",
            "departmentcode": "department",
            "dept": "department",
            "deptname": "department",
            "deptcode": "department",
            "email": "email",
            "emailid": "email",
            "mobile": "mobile",
            "mobileno": "mobile",
            "mobilenumber": "mobile",
            "phone": "mobile",
            "phonenumber": "mobile",
            "designation": "designation",
            "post": "designation",
            "username": "username",
            "loginusername": "username",
            "password": "password",
            "loginpassword": "password",
            "isactive": "is_active",
        }

        column_map = {}

        for column in dataframe.columns:
            canonical = aliases.get(
                self.normalize_column(column)
            )

            if canonical and canonical not in column_map:
                column_map[canonical] = column

        missing = [
            field
            for field in ("department",)
            if field not in column_map
        ]

        if (
            "full_name" not in column_map
            and "first_name" not in column_map
        ):
            missing.append("Name or First Name")

        if missing:
            return Response(
                {
                    "detail": (
                        "Required columns missing: "
                        + ", ".join(missing)
                    ),
                    "required_columns": [
                        "Name",
                        "Department",
                    ],
                    "optional_columns": [
                        "Employee ID (optional; generated if blank)",
                        "Last Name",
                        "Email",
                        "Mobile",
                        "Designation",
                        "Username (creates or links faculty login)",
                        "Password (required only for a new login)",
                        "Is Active",
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        def cell(row, field):
            column = column_map.get(field)

            if column is None:
                return ""

            return self.clean(row[column])

        added = 0
        updated = 0
        logins_linked = 0
        logins_created = 0
        active_without_login = 0
        skipped = 0
        errors = []
        seen_employee_ids = set()

        for index, row in dataframe.iterrows():
            excel_row = int(index) + 2

            employee_id = cell(row, "employee_id")
            department_text = cell(row, "department")
            full_name = cell(row, "full_name")
            first_name = cell(row, "first_name")
            last_name = cell(row, "last_name")

            if not any([
                employee_id,
                department_text,
                full_name,
                first_name,
                last_name,
            ]):
                continue

            if full_name:
                parts = full_name.split(maxsplit=1)
                first_name = parts[0]
                last_name = parts[1] if len(parts) > 1 else ""

            if not first_name:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": "Faculty name is required.",
                })
                skipped += 1
                continue

            if not department_text:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": "Department is required.",
                })
                skipped += 1
                continue

            email = cell(row, "email")
            mobile = cell(row, "mobile")
            designation = cell(row, "designation")
            username = cell(row, "username")
            password = cell(row, "password")
            active_text = cell(row, "is_active").lower()

            if not employee_id:
                identity = (
                    email.casefold()
                    or mobile
                    or f"{first_name} {last_name}|{department_text}".casefold()
                )
                employee_id = "AUTO-" + hashlib.sha256(
                    identity.encode("utf-8")
                ).hexdigest()[:24]

            employee_key = employee_id.casefold()
            if employee_key in seen_employee_ids:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": (
                        "Duplicate faculty identity in this file. Add a "
                        "unique Employee ID for faculty with the same name."
                    ),
                })
                skipped += 1
                continue
            seen_employee_ids.add(employee_key)

            if active_text in {"true", "1", "yes", "active"}:
                is_active = True
            elif active_text in {"false", "0", "no", "inactive"}:
                is_active = False
            elif active_text == "":
                is_active = True
            else:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": "Is Active must be Yes/No or True/False.",
                })
                skipped += 1
                continue

            try:
                with transaction.atomic():
                    department = self.get_department(department_text)

                    faculty = (
                        Faculty.objects.select_for_update()
                        .filter(employee_id__iexact=employee_id)
                        .first()
                    )

                    is_new = faculty is None

                    if is_new:
                        faculty = Faculty(employee_id=employee_id)

                    faculty.first_name = first_name
                    faculty.last_name = last_name
                    faculty.department = department
                    faculty.email = email
                    faculty.mobile = mobile
                    faculty.designation = designation
                    faculty.is_active = is_active
                    faculty.save()

                    if not faculty.is_active:
                        self.deactivate_linked_login(faculty)

                    else:
                        if password and not username:
                            raise ValidationError({
                                "username": (
                                    "Username is required when a password "
                                    "is provided."
                                )
                            })

                        if username:
                            linked = self.link_existing_login(
                                faculty,
                                username,
                            )
                            if linked == "linked":
                                logins_linked += 1
                            elif not linked:
                                if not password:
                                    raise ValidationError({
                                        "password": (
                                            "A password is required to create "
                                            "a new login."
                                        )
                                    })
                                create_faculty_login(
                                    faculty=faculty,
                                    username=username,
                                    password=password,
                                )
                                logins_created += 1
                        else:
                            active_without_login += 1

                    if is_new:
                        added += 1
                    else:
                        updated += 1

            except ValidationError as exc:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": exc.detail,
                })
                skipped += 1

            except IntegrityError:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": (
                        "Duplicate record or database constraint error. "
                        "Changes to this row were rolled back."
                    ),
                })
                skipped += 1

            except Exception:
                errors.append({
                    "row": excel_row,
                    "employee_id": employee_id,
                    "error": (
                        "This row could not be saved; its changes were "
                        "rolled back."
                    ),
                })
                skipped += 1

        return Response(
            {
                "detail": "Faculty import process complete.",
                "total_rows": int(len(dataframe)),
                "added": added,
                "updated": updated,
                "logins_linked": logins_linked,
                "logins_created": logins_created,
                "active_without_login": active_without_login,
                "passwords_changed": 0,
                "skipped": skipped,
                "errors_count": len(errors),
                "errors": errors,
            },
            status=status.HTTP_200_OK,
        )
