from datetime import date, datetime, time, timedelta
from io import BytesIO
import re

import pandas as pd
from openpyxl import Workbook

from django.db import transaction
from django.http import HttpResponse
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import UserProfile
from accounts.permissions import IsExamOperator
from faculty.models import Subject

from .models import ExamSession, ExamTimetableEntry
from .serializers import ExamTimetableEntrySerializer


FIELD_ALIASES = {
    "subjectcode": "subject_code",
    "papercode": "subject_code",
    "papersubjectcode": "subject_code",
    "coursecode": "subject_code",
    "subject": "subject_code",
    "paper": "subject_code",
    "examdate": "exam_date",
    "dateofexam": "exam_date",
    "date": "exam_date",
    "starttime": "start_time",
    "from": "start_time",
    "timefrom": "start_time",
    "start": "start_time",
    "endtime": "end_time",
    "to": "end_time",
    "timeto": "end_time",
    "end": "end_time",
    "session": "session_name",
    "sessionname": "session_name",
    "examsession": "session_name",
    "academicyear": "academic_year",
    "examtype": "exam_type",
    "reportingtime": "reporting_time",
    "facultyreportingtime": "faculty_reporting_time",
    "exammode": "exam_mode",
    "relieverrequired": "reliever_required",
    "mode": "exam_mode",
}


class TimetableExcelImportAPIView(APIView):
    TIME_OF_DAY_SESSION_NAMES = {"morning", "afternoon", "full_day"}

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
    def _clean(value):
        if value is None or pd.isna(value):
            return ""
        text = str(value).strip()
        return "" if text.casefold() in {"nan", "none", "null"} else text

    @staticmethod
    def _parse_date(value):
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        text = TimetableExcelImportAPIView._clean(value)
        for pattern in (
            "%Y-%m-%d",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d %H:%M:%S.%f",
            "%d/%m/%Y",
            "%d-%m-%Y",
            "%m/%d/%Y",
        ):
            try:
                return datetime.strptime(text, pattern).date()
            except ValueError:
                continue
        parsed = pd.to_datetime(text, errors="coerce", dayfirst=True)
        if pd.isna(parsed):
            raise ValueError("Use a valid exam date (for example DD/MM/YYYY).")
        return parsed.date()

    @staticmethod
    def _parse_time(value):
        if isinstance(value, time):
            return value.replace(microsecond=0)
        if isinstance(value, datetime):
            return value.time().replace(microsecond=0)
        text = TimetableExcelImportAPIView._clean(value)
        if not text:
            raise ValueError("Start and end times are required.")
        for pattern in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p"):
            try:
                return datetime.strptime(text.upper(), pattern).time()
            except ValueError:
                continue
        try:
            fraction = float(text)
        except ValueError as exc:
            raise ValueError("Use a valid time such as 09:00 or 2:30 PM.") from exc
        if 0 <= fraction < 1:
            return (datetime.min + timedelta(days=fraction)).time().replace(
                microsecond=0
            )
        raise ValueError("Use a valid time such as 09:00 or 2:30 PM.")

    @classmethod
    def _read_file(cls, uploaded_file):
        extension = uploaded_file.name.rsplit(".", 1)[-1].casefold()
        if extension == "csv":
            return pd.read_csv(uploaded_file, dtype=object, keep_default_na=False)
        if extension == "xlsx":
            dataframe = pd.read_excel(
                uploaded_file,
                dtype=object,
                header=None,
            )
            required = {
                "subject_code",
                "exam_date",
                "start_time",
                "end_time",
            }
            for header_index, row in dataframe.head(25).iterrows():
                columns = cls._column_map(row.tolist())
                if required.issubset(columns):
                    body = dataframe.iloc[header_index + 1:].copy()
                    body.columns = row.tolist()
                    body = body.reset_index(drop=True)
                    body.attrs["header_row_index"] = int(header_index)
                    return body
            return dataframe
        raise ValueError("Upload a .xlsx or .csv timetable file.")

    @classmethod
    def _column_map(cls, columns):
        result = {}
        for column in columns:
            key = re.sub(r"[^a-z0-9]", "", str(column).casefold())
            canonical = FIELD_ALIASES.get(key)
            if canonical and canonical not in result:
                result[canonical] = column
        return result

    @staticmethod
    def _resolve_session(session_name, academic_year, exam_date):
        session_name = session_name.strip()
        if session_name.casefold() in (
            TimetableExcelImportAPIView.TIME_OF_DAY_SESSION_NAMES
        ):
            session_name = ""

        sessions = ExamSession.objects.filter(
            is_active=True,
        )
        for time_of_day in (
            TimetableExcelImportAPIView.TIME_OF_DAY_SESSION_NAMES
        ):
            sessions = sessions.exclude(
                session_name__iexact=time_of_day
            )

        if session_name:
            matching_sessions = sessions.filter(
                session_name__iexact=session_name
            )
            if academic_year:
                matching_sessions = matching_sessions.filter(
                    academic_year__iexact=academic_year
                )
            sessions = matching_sessions.filter(
                start_date__lte=exam_date,
                end_date__gte=exam_date,
            )
        elif academic_year:
            sessions = sessions.filter(
                academic_year__iexact=academic_year,
                start_date__lte=exam_date,
                end_date__gte=exam_date,
            )
        else:
            sessions = sessions.filter(
                start_date__lte=exam_date,
                end_date__gte=exam_date,
            )

        matches = list(sessions.order_by("pk")[:2])
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(
                "The examination session is ambiguous. Include the official "
                "examination name and Academic Year, not Morning/Afternoon."
            )

        session_name = session_name or "MSBTE"
        academic_year = academic_year or (
            f"{exam_date.year}-{(exam_date.year + 1) % 100:02d}"
        )
        named_sessions_query = ExamSession.objects.filter(
            is_active=True,
            academic_year__iexact=academic_year,
        )
        for time_of_day in (
            TimetableExcelImportAPIView.TIME_OF_DAY_SESSION_NAMES
        ):
            named_sessions_query = named_sessions_query.exclude(
                session_name__iexact=time_of_day
            )
        if session_name != "MSBTE":
            named_sessions_query = named_sessions_query.filter(
                session_name__iexact=session_name
            )
        named_sessions = list(named_sessions_query.order_by("pk")[:2])
        if len(named_sessions) > 1:
            raise ValueError(
                "Multiple active examination sessions have this Academic "
                "Year. Include the official examination name in the import."
            )
        if named_sessions:
            session = named_sessions[0]
            changed_fields = []
            if exam_date < session.start_date:
                session.start_date = exam_date
                changed_fields.append("start_date")
            if exam_date > session.end_date:
                session.end_date = exam_date
                changed_fields.append("end_date")
            if changed_fields:
                session.save(update_fields=changed_fields)
            return session

        return ExamSession.objects.create(
            session_name=session_name,
            academic_year=academic_year,
            start_date=exam_date,
            end_date=exam_date,
            is_active=True,
        )

    def get(self, request):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "MSBTE Timetable"
        worksheet.append([
            "Subject Code",
            "Exam Date",
            "Start Time",
            "End Time",
            "Session",
            "Academic Year",
            "Exam Type",
            "Reporting Time",
            "Faculty Reporting Time",
            "Reliever Required",
        ])
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        for column, width in {
            "A": 18,
            "B": 16,
            "C": 16,
            "D": 16,
            "E": 20,
            "F": 18,
            "G": 18,
            "H": 18,
            "I": 22,
            "J": 20,
        }.items():
            worksheet.column_dimensions[column].width = width
        instructions = workbook.create_sheet("Instructions")
        instructions.append(["MSBTE timetable import template"])
        instructions.append([
            "Required: Subject Code, Exam Date, Start Time and End Time."
        ])
        instructions.append([
            "Import the Student workbook first so Appearing Subject codes "
            "exist in the subject catalog."
        ])
        instructions.append([
            "If Session or Academic Year is blank, an MSBTE session is "
            "created from the exam date."
        ])
        instructions.append([
            "Dates accept DD/MM/YYYY or YYYY-MM-DD. Times accept 24-hour "
            "values such as 09:00 or AM/PM values."
        ])
        instructions.append([
            "Choose Timetable import for written exams or Online Exam TT "
            "import for online exams. For online exams, set Reliever Required "
            "to Yes or No."
        ])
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
            'attachment; filename="msbte_timetable_template.xlsx"'
        )
        return response

    def post(self, request):
        if not self.can_import(request.user):
            return Response(
                {"detail": "Only Admin or Exam Coordinator can import timetables."},
                status=status.HTTP_403_FORBIDDEN,
            )

        uploaded_file = request.FILES.get("file")
        if uploaded_file is None:
            return Response(
                {"detail": "Upload the timetable using the 'file' field."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        import_mode = self._clean(request.data.get("import_mode", "")).upper()
        if import_mode and import_mode not in {"WRITTEN", "ONLINE"}:
            return Response(
                {"detail": "Import mode must be WRITTEN or ONLINE."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            dataframe = self._read_file(uploaded_file)
        except (ValueError, ImportError, OSError, pd.errors.ParserError) as error:
            return Response(
                {"detail": str(error)},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            return Response(
                {"detail": "The file could not be read. Check that it is a valid .xlsx or .csv file."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if dataframe.empty:
            return Response(
                {"detail": "The timetable file contains no rows."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        column_map = self._column_map(dataframe.columns)
        required = ("subject_code", "exam_date", "start_time", "end_time")
        missing = [field for field in required if field not in column_map]
        if missing:
            return Response(
                {
                    "detail": "Required columns are missing: " + ", ".join(missing),
                    "required_columns": [
                        "Subject Code",
                        "Exam Date",
                        "Start Time",
                        "End Time",
                    ],
                    "optional_columns": [
                        "Session",
                        "Academic Year",
                        "Exam Type",
                        "Reporting Time",
                        "Faculty Reporting Time",
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        prepared = []
        errors = []
        seen_keys = set()

        for index, row in dataframe.iterrows():
            excel_row = (
                int(index)
                + int(dataframe.attrs.get("header_row_index", 0))
                + 2
            )
            values = {
                field: self._clean(row[column])
                for field, column in column_map.items()
            }
            if not any(values.values()):
                continue

            try:
                subject_code = values.get("subject_code", "")
                row_exam_mode = values.get("exam_mode", "").upper()
                subject = Subject.objects.get(
                    subject_code__iexact=subject_code,
                    is_active=True,
                )
                exam_date = self._parse_date(values.get("exam_date"))
                session = self._resolve_session(
                    values.get("session_name", ""),
                    values.get("academic_year", ""),
                    exam_date,
                )
                start_time = self._parse_time(values.get("start_time"))
                end_time = self._parse_time(values.get("end_time"))
                reporting_time = values.get("reporting_time", "")
                if reporting_time:
                    reporting_time = self._parse_time(reporting_time)
                else:
                    reporting_time = None
                faculty_reporting_time = values.get(
                    "faculty_reporting_time",
                    "",
                )
                if faculty_reporting_time:
                    faculty_reporting_time = self._parse_time(
                        faculty_reporting_time
                    )
                else:
                    faculty_reporting_time = None
                existing = list(
                    ExamTimetableEntry.objects.filter(
                        exam_session=session,
                        subject=subject,
                        exam_date=exam_date,
                    ).order_by("pk")[:2]
                )
                if len(existing) > 1:
                    raise ValueError(
                        "Multiple matching timetable entries already exist; "
                        "resolve the duplicates before importing."
                    )

                reliever_required = values.get("reliever_required", "").casefold()
                if reliever_required in {"yes", "true", "1"}:
                    reliever_required = True
                elif reliever_required in {"no", "false", "0"}:
                    reliever_required = False
                elif reliever_required == "":
                    reliever_required = (
                        existing[0].reliever_required if existing else None
                    )
                else:
                    raise ValueError(
                        "Reliever Required must be Yes or No."
                    )

                key = (session.pk, subject.pk, exam_date)
                if key in seen_keys:
                    raise ValueError(
                        "Duplicate subject/date/session row in this file."
                    )
                seen_keys.add(key)

                payload = {
                    "exam_session": session.pk,
                    "subject": subject.pk,
                    "exam_date": exam_date,
                    "start_time": start_time,
                    "end_time": end_time,
                    "exam_type": (
                        values.get("exam_type")
                        or (existing[0].exam_type if existing else "MSBTE")
                    ),
                    "reporting_time": (
                        reporting_time
                        if reporting_time is not None
                        else (existing[0].reporting_time if existing else None)
                    ),
                    "faculty_reporting_time": (
                        faculty_reporting_time
                        if faculty_reporting_time is not None
                        else (
                            existing[0].faculty_reporting_time
                            if existing
                            else None
                        )
                    ),
                    "exam_mode": (
                        import_mode
                        or row_exam_mode
                        or (existing[0].exam_mode if existing else "WRITTEN")
                    ),
                    "reliever_required": reliever_required,
                }
                serializer = ExamTimetableEntrySerializer(
                    instance=existing[0] if existing else None,
                    data=payload,
                )
                if not serializer.is_valid():
                    raise ValueError("; ".join(
                        f"{field}: {', '.join(messages)}"
                        for field, messages in serializer.errors.items()
                    ))
                prepared.append((serializer, bool(existing), excel_row))
            except Subject.DoesNotExist:
                errors.append({
                    "row": excel_row,
                    "error": (
                        f"Active subject '{values.get('subject_code', '')}' "
                        "was not found."
                    ),
                })
            except Subject.MultipleObjectsReturned:
                errors.append({
                    "row": excel_row,
                    "error": (
                        f"Subject code '{values.get('subject_code', '')}' "
                        "is ambiguous."
                    ),
                })
            except (ValueError, TypeError, KeyError) as error:
                errors.append({"row": excel_row, "error": str(error)})

        if errors:
            return Response(
                {
                    "detail": "Timetable import was not saved. Fix the listed rows and retry.",
                    "errors": errors,
                    "added": 0,
                    "updated": 0,
                    "skipped": len(errors),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not prepared:
            return Response(
                {"detail": "No non-empty timetable rows were found."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        added = 0
        updated = 0
        with transaction.atomic():
            for serializer, is_update, _excel_row in prepared:
                serializer.save()
                if is_update:
                    updated += 1
                else:
                    added += 1

        return Response(
            {
                "message": "Timetable import completed.",
                "total_valid_rows": len(prepared),
                "added": added,
                "updated": updated,
                "skipped": 0,
                "errors": [],
            },
            status=status.HTTP_200_OK,
        )
