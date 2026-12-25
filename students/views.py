
import re
from decimal import Decimal, InvalidOperation
from io import BytesIO

from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse

from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation
from rest_framework import generics, status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Department, Semester, Student
from .serializers import (
    DepartmentSerializer,
    SemesterSerializer,
    StudentDashboardSerializer,
    StudentSerializer,
)
from accounts.models import StudentRegistrationOTP, UserProfile
from accounts.permissions import (
    IsExamManagementReadOnly,
    IsExamOperator,
    IsExamOperatorOrReadOnly,
)
from faculty.models import Subject

from ml.excel_reader import read_student_excel


class StudentExcelTemplateAPIView(APIView):
    permission_classes = [IsExamOperator]

    def get(self, request):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet.title = "Students"
        worksheet.append([
            "Enrollment No",
            "Seat No",
            "Name",
            "Dept",
            "Semester",
            "Year",
            "Academic Year",
            "Course Code",
            "Division",
            "Mobile",
            "Appearing Subject",
            "Backlog Subject Codes",
        ])
        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = worksheet.dimensions
        seat_number_validation = DataValidation(
            type="custom",
            formula1=(
                '=AND(B2<>"",IFERROR(VALUE(B2)>=0,FALSE),'
                'IFERROR(VALUE(B2)=INT(VALUE(B2)),FALSE))'
            ),
            allow_blank=False,
        )
        seat_number_validation.error = (
            "Enter a required numeric Seat No using digits only."
        )
        seat_number_validation.errorTitle = "Invalid Seat No"
        seat_number_validation.showErrorMessage = True
        seat_number_validation.prompt = (
            "Required: enter a numeric Seat No. Format as text to preserve "
            "leading zeroes."
        )
        seat_number_validation.promptTitle = "Seat No is required"
        seat_number_validation.showInputMessage = True
        worksheet.add_data_validation(seat_number_validation)
        seat_number_validation.add("B2:B501")
        for column, width in {
            "A": 20,
            "B": 16,
            "C": 28,
            "D": 20,
            "E": 14,
            "F": 12,
            "G": 18,
            "H": 16,
            "I": 14,
            "J": 16,
            "K": 30,
            "L": 30,
        }.items():
            worksheet.column_dimensions[column].width = width
        for row_number in range(2, 502):
            worksheet[f"A{row_number}"].number_format = "@"
            worksheet[f"B{row_number}"].number_format = "@"

        instructions = workbook.create_sheet("Instructions")
        instructions.append(["Student import template"])
        instructions.append([
            "Required: Enrollment No, Seat No, Name, Dept and Semester. Use "
            "Appearing Subject to restrict this student to matching exam papers."
        ])
        instructions.append([
            "Enrollment No and Seat No must contain digits only. Keep them "
            "as text in Excel if they have leading zeroes."
        ])
        instructions.append([
            "Student email is collected during registration and is not "
            "imported from this file."
        ])
        instructions.append([
            "Dept matches existing records when found; missing departments "
            "and semester numbers are created during import."
        ])
        instructions.append([
            "Appearing Subject accepts one or more subject codes separated "
            "by commas or semicolons. Subject codes seed the subject catalog "
            "for timetable import."
        ])
        instructions.append([
            "Academic Year defaults to the Semester's academic year when "
            "left blank. Course Code is imported exactly as entered."
        ])
        instructions.append([
            "Backlog Subject Codes are optional; separate multiple codes "
            "with commas or semicolons."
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
            'attachment; filename="student_import_template.xlsx"'
        )
        return response


class DepartmentListAPIView(APIView):
    permission_classes = [IsExamOperatorOrReadOnly]

    def get(self, request):
        departments = Department.objects.all()
        serializer = DepartmentSerializer(departments, many=True)
        return Response(serializer.data)

    def post(self, request):
        serializer = DepartmentSerializer(data=request.data)

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class SemesterListAPIView(APIView):
    permission_classes = [IsExamOperatorOrReadOnly]

    def get(self, request):
        semesters = Semester.objects.all()
        serializer = SemesterSerializer(semesters, many=True)
        return Response(serializer.data)

    def post(self, request):
        serializer = SemesterSerializer(data=request.data)

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StudentListAPIView(APIView):
    permission_classes = [IsExamManagementReadOnly]

    def get(self, request):
        students = Student.objects.select_related(
            "department", "semester"
        ).all()
        serializer = StudentSerializer(students, many=True)
        return Response(serializer.data)

    def post(self, request):
        serializer = StudentSerializer(data=request.data)

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StudentDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Student.objects.select_related(
        "department", "semester"
    ).prefetch_related("backlog_subjects")
    serializer_class = StudentSerializer
    permission_classes = [IsExamManagementReadOnly]


class StudentDashboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        profile = UserProfile.objects.filter(user=request.user).first()
        if profile is None or profile.role != UserProfile.Role.STUDENT:
            return Response(
                {"detail": "This account is not registered as a student."},
                status=status.HTTP_403_FORBIDDEN,
            )

        enrollment_number = (
            StudentRegistrationOTP.objects.filter(
                username__iexact=request.user.username,
                is_verified=True,
            )
            .order_by("-created_at")
            .values_list("enrollment_number", flat=True)
            .first()
        )

        student = Student.objects.select_related(
            "department", "semester"
        ).filter(
            enrollment_number__iexact=enrollment_number or request.user.username.strip(),
            is_active=True,
        ).first()
        if student is None:
            profile_mobile = (profile.mobile or "").strip()
            user_email = (request.user.email or "").strip()
            if profile_mobile and user_email:
                matches = Student.objects.select_related(
                    "department", "semester"
                ).filter(
                    mobile=profile_mobile,
                    email__iexact=user_email,
                    is_active=True,
                )
                if matches.count() == 1:
                    student = matches.first()

        if student is None:
            unresolved_enrollment = (
                enrollment_number or request.user.username.strip()
            )
            return Response(
                {
                    "detail": (
                        f"The login '{unresolved_enrollment}' is not linked "
                        "to an active college student record. A login name "
                        "alone cannot identify the student. Use the secure "
                        "account-link form to verify the enrollment number "
                        "with the email saved in the college record. If the "
                        "enrollment number is not found, the Exam Coordinator "
                        "must import or correct the student Excel record."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response(StudentDashboardSerializer(student).data)


class StudentExcelImportAPIView(APIView):
    parser_classes = [MultiPartParser, FormParser]
    permission_classes = [IsExamOperator]

    def post(self, request):
        uploaded_file = request.FILES.get("file")

        if uploaded_file is None:
            return Response(
                {
                    "error": (
                        "Upload an Excel or CSV file using the 'file' field."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            dataframe = read_student_excel(uploaded_file)
        except (ValueError, Exception) as exc:
            return Response(
                {"error": str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        def clean(value):
            if value is None:
                return ""
            return str(value).strip()

        def column_key(value):
            return " ".join(
                str(value).strip().lower().replace("_", " ").split()
            ).replace(".", "")

        aliases = {
            "enrollmentno": "enrollment",
            "enrollment no": "enrollment",
            "enrollment number": "enrollment",
            "enrollment": "enrollment",
            "course code": "course_code",
            "coursecode": "course_code",
            "academic year": "academic_year",
            "academicyear": "academic_year",
            "year": "year_of_study",
            "year of study": "year_of_study",
            "seatno": "seat",
            "seat no": "seat",
            "seat number": "seat",
            "rollno": "seat",
            "roll no": "seat",
            "div": "division",
            "division": "division",
            "class division": "division",
            "section": "division",
            "name": "name",
            "student name": "name",
            "dept": "department",
            "department": "department",
            "semester": "semester",
            "semester number": "semester",
            "semester no": "semester",
            "mobile": "mobile",
            "mobile number": "mobile",
            "phone": "mobile",
            "backlog subject codes": "backlog_subjects",
            "backlogsubjectcodes": "backlog_subjects",
            "backlog subject code": "backlog_subjects",
            "backlog subjects": "backlog_subjects",
            "backlog subject": "backlog_subjects",
            "kt subject codes": "backlog_subjects",
            "atkt subject codes": "backlog_subjects",
            "appearing subject": "appearing_subjects",
            "appearing subjects": "appearing_subjects",
            "appearing subject code": "appearing_subjects",
            "appearing subject codes": "appearing_subjects",
            "appearing subject code(s)": "appearing_subjects",
            "appearingsubject": "appearing_subjects",
            "appearingsubjects": "appearing_subjects",
        }

        column_map = {}
        for column in dataframe.columns:
            key = column_key(column)
            canonical = aliases.get(key)
            if canonical:
                column_map[canonical] = column

        required = ["enrollment", "seat", "name", "department", "semester"]
        missing = [field for field in required if field not in column_map]

        if missing:
            return Response(
                {
                    "error": (
                        "Required columns are missing from the spreadsheet: "
                        + ", ".join(missing)
                    ),
                    "required_columns": [
                        "Enrollment No",
                        "Seat No",
                        "Name",
                        "Dept",
                        "Semester",
                    ],
                    "optional_columns": [
                        "Division",
                        "Academic Year",
                        "Course Code",
                        "Mobile",
                        "Appearing Subject Codes (comma-separated)",
                        "Backlog Subject Codes (comma-separated)",
                    ],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        prepared = []
        errors = []
        appearing_subject_conflicts = {}
        overlong_appearing_subjects = {}
        unrestricted_appearing_rows = set()

        def numeric_identifier(value, label, excel_row):
            text = clean(value)
            if not text:
                return ""
            if re.fullmatch(r"\d+", text):
                return text
            try:
                number = Decimal(text)
            except InvalidOperation:
                number = None
            if number is not None and number.is_finite() and number >= 0:
                if number == number.to_integral_value():
                    return format(number.quantize(Decimal("1")), "f")
            errors.append({
                "row": excel_row,
                "error": f"{label} must contain digits only.",
            })
            return None

        for index, row in dataframe.iterrows():
            excel_row = index + 2

            enrollment = numeric_identifier(
                row[column_map["enrollment"]], "Enrollment No", excel_row
            )
            seat_number = (
                numeric_identifier(row[column_map["seat"]], "Seat No", excel_row)
                if "seat" in column_map else ""
            )
            full_name = clean(row[column_map["name"]])
            department_text = clean(row[column_map["department"]])
            semester_text = clean(row[column_map["semester"]])
            academic_year = (
                clean(row[column_map["academic_year"]])
                if "academic_year" in column_map else ""
            )
            year_of_study = (
                clean(row[column_map["year_of_study"]])
                if "year_of_study" in column_map else ""
            )
            appearing_codes = []
            if "appearing_subjects" in column_map:
                appearing_codes = [
                    code.strip()
                    for code in re.split(
                        r"[,;|\n]+",
                        clean(row[column_map["appearing_subjects"]]),
                    )
                    if code.strip()
                ]
            backlog_codes = []
            if "backlog_subjects" in column_map:
                backlog_codes = [
                    code.strip()
                    for code in re.split(
                        r"[,;|\n]+",
                        clean(row[column_map["backlog_subjects"]]),
                    )
                    if code.strip()
                ]

            if not enrollment and not full_name:
                continue
            if enrollment is None or seat_number is None:
                continue
            if not department_text:
                errors.append({
                    "row": excel_row,
                    "enrollment_number": enrollment,
                    "error": "Department is required.",
                })
                continue
            if not seat_number:
                errors.append({
                    "row": excel_row,
                    "enrollment_number": enrollment,
                    "error": "Seat No is required and must contain digits only.",
                })
                continue
            if year_of_study:
                year_match = re.search(r"\d+", year_of_study)
                if not year_match or int(year_match.group()) < 1:
                    errors.append({
                        "row": excel_row,
                        "enrollment_number": enrollment,
                        "error": "Year must be a positive year number.",
                    })
                    continue
                year_of_study = year_match.group()

            if not enrollment or not full_name:
                errors.append({
                    "row": excel_row,
                    "error": "Enrollment No and student Name are required.",
                })
                continue

            parts = full_name.split(maxsplit=1)
            first_name = parts[0]
            last_name = parts[1] if len(parts) > 1 else ""

            departments = Department.objects.filter(
                Q(department_code__iexact=department_text)
                | Q(department_name__iexact=department_text)
            ).distinct()
            if departments.count() > 1:
                errors.append({
                    "row": excel_row,
                    "enrollment_number": enrollment,
                    "error": f"Department '{department_text}' is ambiguous.",
                })
                continue
            department = departments.first()
            if department is None:
                code_and_name = re.match(
                    r"^([A-Za-z0-9_-]{1,20})\s*[-:]\s*(.+)$",
                    department_text,
                )
                department_code = (
                    code_and_name.group(1).upper()
                    if code_and_name
                    else re.sub(r"[^A-Za-z0-9]", "", department_text).upper()[:20]
                )
                department_name = (
                    code_and_name.group(2).strip()
                    if code_and_name
                    else department_text
                )
                department = Department.objects.create(
                    department_code=department_code,
                    department_name=department_name,
                )

            semester_match = re.search(r"\d+", semester_text)
            if not semester_match:
                errors.append({
                    "row": excel_row,
                    "enrollment_number": enrollment,
                    "error": (
                        f"Semester '{semester_text}' is invalid. Enter a "
                        "semester number such as 1 through 8."
                    ),
                })
                continue
            semester_number = int(semester_match.group())
            semester, _ = Semester.objects.get_or_create(
                semester_number=semester_number,
                defaults={
                    "academic_year": academic_year or "Not specified",
                },
            )

            appearing_subjects = []
            mismatched_appearing_subjects = []
            for code in appearing_codes:
                if len(code) > 30:
                    overlong_appearing_subjects.setdefault(code, []).append(
                        excel_row
                    )
                    continue
                subject = Subject.objects.select_related(
                    "department",
                    "semester",
                ).filter(
                    subject_code__iexact=code
                ).first()
                if subject is None:
                    subject = Subject.objects.create(
                        subject_code=code,
                        subject_name=code,
                        department=department,
                        semester=semester,
                    )
                elif (
                    subject.department_id != department.pk
                    or subject.semester_id != semester.pk
                ):
                    mismatched_appearing_subjects.append(subject)
                    continue
                appearing_subjects.append(subject)
            if mismatched_appearing_subjects:
                for subject in mismatched_appearing_subjects:
                    conflict_key = (
                        subject.subject_code.casefold(),
                        subject.department_id,
                        subject.semester_id,
                        department.pk,
                        semester.pk,
                    )
                    conflict = appearing_subject_conflicts.setdefault(
                        conflict_key,
                        {
                            "subject": subject,
                            "department": department,
                            "semester_number": semester_number,
                            "rows": [],
                        },
                    )
                    conflict["rows"].append(excel_row)
            if appearing_codes and not appearing_subjects and (
                mismatched_appearing_subjects
                or any(len(code) > 30 for code in appearing_codes)
            ):
                unrestricted_appearing_rows.add(excel_row)

            backlog_subjects = []
            missing_backlog_codes = []
            ambiguous_backlog_codes = []
            for code in backlog_codes:
                subjects = list(Subject.objects.filter(
                    subject_code__iexact=code,
                    department=department,
                    is_active=True,
                )[:2])
                if not subjects:
                    missing_backlog_codes.append(code)
                elif len(subjects) > 1:
                    ambiguous_backlog_codes.append(code)
                else:
                    backlog_subjects.append(subjects[0])
            if missing_backlog_codes or ambiguous_backlog_codes:
                errors.append({
                    "row": excel_row,
                    "enrollment_number": enrollment,
                    "error": (
                        (
                            "Backlog subject code(s) not found in this "
                            "department: "
                            + ", ".join(missing_backlog_codes)
                            if missing_backlog_codes
                            else ""
                        )
                        + (
                            "; " if missing_backlog_codes and ambiguous_backlog_codes
                            else ""
                        )
                        + (
                            "Ambiguous backlog subject code(s): "
                            + ", ".join(ambiguous_backlog_codes)
                            if ambiguous_backlog_codes
                            else ""
                        )
                    ),
                })
                continue

            prepared.append({
                "enrollment_number": enrollment,
                "seat_number": seat_number,
                "division": clean(row[column_map["division"]])
                    if "division" in column_map else "",
                "course_code": clean(row[column_map["course_code"]])
                    if "course_code" in column_map else "",
                "academic_year": clean(row[column_map["academic_year"]])
                    if "academic_year" in column_map else "",
                "first_name": first_name,
                "last_name": last_name,
                "year_of_study": (
                    year_of_study
                    if year_of_study
                    else str((semester_number + 1) // 2)
                ),
                "department": department,
                "semester": semester,
                "mobile": clean(row[column_map["mobile"]])
                    if "mobile" in column_map else "",
                "backlog_subjects": backlog_subjects,
                "appearing_subjects": appearing_subjects,
                "academic_year": academic_year,
                "row": excel_row,
            })

        warnings = []
        for conflict in appearing_subject_conflicts.values():
            subject = conflict["subject"]
            existing_department = subject.department
            row_numbers = conflict["rows"]
            rows_label = ", ".join(str(row) for row in row_numbers)
            warning = {
                "row": row_numbers[0],
                "rows": row_numbers,
                "warning": (
                    f"{subject.subject_code} is already registered under "
                    f"{existing_department.department_name} "
                    f"({existing_department.department_code}), semester "
                    f"{subject.semester.semester_number}; rows {rows_label} "
                    f"specify {conflict['department'].department_name} "
                    f"({conflict['department'].department_code}), semester "
                    f"{conflict['semester_number']}. Correct the Dept or "
                    "Semester in these rows, or verify the subject catalog "
                    "mapping before importing."
                ),
            }
            unrestricted_rows = [
                row for row in row_numbers
                if row in unrestricted_appearing_rows
            ]
            if unrestricted_rows:
                warning["allocation_warning"] = (
                    f"Rows {', '.join(map(str, unrestricted_rows))} have no "
                    "valid Appearing Subject code "
                    "left, so allocation will consider all exams matching "
                    "their department and semester."
                )
            warnings.append(warning)

        for code, row_numbers in overlong_appearing_subjects.items():
            warning = {
                "row": row_numbers[0],
                "rows": row_numbers,
                "warning": (
                    f"Appearing subject code '{code}' exceeds the 30-character "
                    "limit and was ignored."
                ),
            }
            unrestricted_rows = [
                row for row in row_numbers
                if row in unrestricted_appearing_rows
            ]
            if unrestricted_rows:
                warning["allocation_warning"] = (
                    f"Rows {', '.join(map(str, unrestricted_rows))} have no "
                    "valid Appearing Subject code "
                    "left, so allocation will consider all exams matching "
                    "their department and semester."
                )
            warnings.append(warning)

        added = 0
        updated = 0

        try:
            with transaction.atomic():
                for item in prepared:
                    student = Student.objects.filter(
                        enrollment_number=item["enrollment_number"]
                    ).first()

                    if student is None:
                        student = Student.objects.create(
                            enrollment_number=item["enrollment_number"],
                            course_code=item["course_code"],
                            seat_number=item["seat_number"],
                            division=item["division"],
                            first_name=item["first_name"],
                            last_name=item["last_name"],
                            year_of_study=item["year_of_study"],
                            department=item["department"],
                            semester=item["semester"],
                            academic_year=(
                                item["academic_year"]
                                or item["semester"].academic_year
                            ),
                            mobile=item["mobile"],
                        )
                        if "backlog_subjects" in column_map:
                            student.backlog_subjects.set(
                                item["backlog_subjects"]
                            )
                        if "appearing_subjects" in column_map:
                            student.appearing_subjects.set(
                                item["appearing_subjects"]
                            )
                        added += 1
                    else:
                        student.seat_number = (
                            item["seat_number"] or student.seat_number
                        )
                        student.division = (
                            item["division"] or student.division
                        )
                        student.first_name = item["first_name"]
                        student.last_name = item["last_name"]
                        student.year_of_study = (
                            item["year_of_study"] or student.year_of_study
                        )
                        student.department = item["department"]
                        student.semester = item["semester"]
                        student.academic_year = (
                            item["academic_year"]
                            or item["semester"].academic_year
                        )
                        student.course_code = (
                            item["course_code"] or student.course_code
                        )
                        student.mobile = item["mobile"] or student.mobile
                        student.save()
                        if "backlog_subjects" in column_map:
                            student.backlog_subjects.set(
                                item["backlog_subjects"]
                            )
                        if "appearing_subjects" in column_map:
                            student.appearing_subjects.set(
                                item["appearing_subjects"]
                            )
                        updated += 1

        except Exception as exc:
            return Response(
                {
                    "error": (
                        "The import could not be saved. The database "
                        "transaction was rolled back."
                    ),
                    "details": str(exc),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "message": "Student Excel import process complete.",
                "total_valid_rows": len(prepared),
                "added": added,
                "updated": updated,
                "skipped": len({
                    error["row"]
                    for error in errors
                }),
                "errors": errors,
                "warnings": warnings,
            },
            status=status.HTTP_200_OK,
        )

class StudentEnrollmentLookupAPIView(APIView):
    """
    Find a preloaded student record using the enrollment number.
    Only limited details are returned; full contact details stay private.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        enrollment_number = (
            request.query_params.get("enrollment_number", "").strip()
        )

        if not enrollment_number:
            return Response(
                {"detail": "Enrollment number is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not re.fullmatch(r"\d{1,50}", enrollment_number):
            return Response(
                {
                    "detail": (
                        "Enrollment number must contain digits only."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        student = Student.objects.select_related(
            "department", "semester"
        ).filter(
            enrollment_number__iexact=enrollment_number,
            is_active=True,
        ).first()

        if student is None:
            return Response(
                {
                    "detail": (
                        "No active student record was found for this "
                        "enrollment number. Please contact your college."
                    )
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        full_name = " ".join(
            part for part in [student.first_name, student.last_name] if part
        )

        # Mask the email so the public lookup does not expose full contact data.
        email = student.email or ""
        masked_email = ""
        if email and "@" in email:
            local_part, domain = email.split("@", 1)
            masked_local = (
                local_part[0] + "***" if local_part else "***"
            )
            masked_email = f"{masked_local}@{domain}"

        mobile = (student.mobile or "").strip()
        masked_mobile = (
            f"{'*' * max(len(mobile) - 4, 0)}{mobile[-4:]}"
            if mobile
            else ""
        )
        semester_number = student.semester.semester_number
        provided_year = re.search(r"\d+", student.year_of_study or "")
        year_number = (
            int(provided_year.group())
            if provided_year
            else (semester_number + 1) // 2 if semester_number else None
        )
        year_suffix = (
            "th"
            if year_number in (11, 12, 13)
            else {1: "st", 2: "nd", 3: "rd"}.get(year_number % 10, "th")
            if year_number
            else ""
        )
        year_of_study = (
            f"{year_number}{year_suffix} Year" if year_number else ""
        )

        return Response(
            {
                "enrollment_number": student.enrollment_number,
                "seat_number": student.seat_number,
                "division": student.division,
                "year": year_of_study,
                "academic_year": student.semester.academic_year,
                "name": full_name,
                "first_name": student.first_name,
                "last_name": student.last_name,
                "department": {
                    "id": student.department_id,
                    "name": student.department.department_name,
                    "code": student.department.department_code,
                },
                "semester": {
                    "semester_number": student.semester.semester_number,
                    "academic_year": student.semester.academic_year,
                },
                "email": masked_email,
                "mobile": masked_mobile,
            },
            status=status.HTTP_200_OK,
        )
