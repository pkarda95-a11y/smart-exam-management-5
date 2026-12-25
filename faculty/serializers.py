
from rest_framework import serializers

from faculty.models import Faculty, Subject, FacultySubject
from students.models import Department


class FacultySerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(
        source="department.department_name",
        read_only=True,
    )
    linked_username = serializers.SerializerMethodField()

    class Meta:
        model = Faculty
        fields = [
            "id",
            "employee_id",
            "first_name",
            "last_name",
            "department",
            "department_name",
            "email",
            "mobile",
            "designation",
            "is_active",
            "user",
            "linked_username",
        ]
        read_only_fields = [
            "id",
            "user",
            "linked_username",
        ]

    def validate_employee_id(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError(
                "Employee ID required hai."
            )

        duplicates = Faculty.objects.filter(
            employee_id__iexact=value
        )

        if self.instance:
            duplicates = duplicates.exclude(pk=self.instance.pk)

        if duplicates.exists():
            raise serializers.ValidationError(
                "Ye Employee ID pehle se registered hai."
            )

        return value

    def validate_first_name(self, value):
        value = value.strip()

        if not value:
            raise serializers.ValidationError(
                "First name required hai."
            )

        return value

    def validate_last_name(self, value):
        return value.strip()

    def validate_department(self, value):
        if not Department.objects.filter(
            pk=value.pk,
            is_active=True,
        ).exists():
            raise serializers.ValidationError(
                "Active department select karo."
            )

        return value

    def validate_mobile(self, value):
        value = value.strip()

        if value and not value.replace("+", "").isdigit():
            raise serializers.ValidationError(
                "Mobile number mein sirf digits aur optional + use karo."
            )

        if len(value) > 15:
            raise serializers.ValidationError(
                "Mobile number 15 characters se zyada nahi ho sakta."
            )

        return value

    def validate_email(self, value):
        return value.strip()

    def get_linked_username(self, obj):
        if obj.user_id:
            return obj.user.username

        return None


class SubjectSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(
        source="department.department_name",
        read_only=True,
    )
    semester_name = serializers.CharField(
        source="semester",
        read_only=True,
    )

    class Meta:
        model = Subject
        fields = [
            "id",
            "subject_code",
            "subject_name",
            "department",
            "department_name",
            "semester",
            "semester_name",
            "is_active",
        ]
        read_only_fields = ["id"]


class FacultySubjectSerializer(serializers.ModelSerializer):
    faculty_name = serializers.CharField(
        source="faculty",
        read_only=True,
    )
    subject_name = serializers.CharField(
        source="subject.subject_name",
        read_only=True,
    )

    class Meta:
        model = FacultySubject
        fields = [
            "id",
            "faculty",
            "faculty_name",
            "subject",
            "subject_name",
            "academic_year",
        ]
        read_only_fields = ["id"]
