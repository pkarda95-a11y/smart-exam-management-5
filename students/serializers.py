from rest_framework import serializers
from .models import Department, Semester, Student
from faculty.models import Subject


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = "__all__"


class SemesterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Semester
        fields = "__all__"


class StudentSerializer(serializers.ModelSerializer):
    enrollment_number = serializers.RegexField(
        regex=r"^\d+$",
        max_length=50,
        error_messages={"invalid": "Enrollment number must contain digits only."},
    )

    class Meta:
        model = Student
        fields = "__all__"


class StudentBacklogSubjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subject
        fields = [
            "id",
            "subject_code",
            "subject_name",
            "department",
            "semester",
        ]


class StudentDashboardSerializer(StudentSerializer):
    department = serializers.SerializerMethodField()
    semester = serializers.SerializerMethodField()
    backlog_subjects = StudentBacklogSubjectSerializer(
        many=True,
        read_only=True,
    )

    class Meta(StudentSerializer.Meta):
        fields = StudentSerializer.Meta.fields

    def get_department(self, student):
        return {
            "id": student.department_id,
            "department_code": student.department.department_code,
            "department_name": student.department.department_name,
        }

    def get_semester(self, student):
        return {
            "id": student.semester_id,
            "semester_number": student.semester.semester_number,
            "academic_year": student.semester.academic_year,
        }
