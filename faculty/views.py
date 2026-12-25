
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from accounts.models import UserProfile
from accounts.permissions import IsExamManagementReadOnly
from faculty.account_service import create_faculty_login
from faculty.models import Faculty
from faculty.serializers import FacultySerializer


User = get_user_model()


class FacultyViewSet(viewsets.ModelViewSet):
    serializer_class = FacultySerializer
    permission_classes = [IsExamManagementReadOnly]

    queryset = (
        Faculty.objects.select_related("department", "user")
        .all()
        .order_by("first_name", "last_name", "employee_id")
    )

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params

        department = params.get("department", "").strip()
        is_active = params.get("is_active")
        search = params.get("search", "").strip()

        if department:
            if department.isdigit():
                queryset = queryset.filter(department_id=int(department))
            else:
                queryset = queryset.filter(
                    Q(department__department_code__iexact=department)
                    | Q(department__department_name__iexact=department)
                )

        if is_active is not None:
            value = is_active.strip().lower()

            if value in {"true", "1", "yes", "active"}:
                queryset = queryset.filter(is_active=True)
            elif value in {"false", "0", "no", "inactive"}:
                queryset = queryset.filter(is_active=False)

        if search:
            queryset = queryset.filter(
                Q(employee_id__icontains=search)
                | Q(first_name__icontains=search)
                | Q(last_name__icontains=search)
                | Q(email__icontains=search)
                | Q(mobile__icontains=search)
            )

        return queryset

    def can_manage_faculty_accounts(self):
        user = self.request.user

        if not user.is_authenticated:
            return False

        if user.is_superuser or user.is_staff:
            return True

        return UserProfile.objects.filter(
            user=user,
            is_active=True,
            role__in=[
                UserProfile.Role.ADMIN,
                UserProfile.Role.EXAM_COORDINATOR,
            ],
        ).exists()

    def manager_denied_response(self):
        if self.can_manage_faculty_accounts():
            return None

        return Response(
            {
                "detail": (
                    "Only Admin or Exam Coordinator can manage "
                    "faculty records and accounts."
                )
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    def create(self, request, *args, **kwargs):
        denied = self.manager_denied_response()
        if denied:
            return denied

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            faculty = serializer.save()
            credentials = None

            if faculty.is_active:
                user, temporary_password = create_faculty_login(
                    faculty=faculty,
                    username=request.data.get("username"),
                    password=request.data.get("password"),
                    return_credentials=True,
                )

                credentials = {
                    "username": user.username,
                    "temporary_password": temporary_password,
                }

        response_data = self.get_serializer(faculty).data

        if credentials:
            response_data["generated_credentials"] = credentials

        return Response(
            response_data,
            status=status.HTTP_201_CREATED,
        )

    def update(self, request, *args, **kwargs):
        denied = self.manager_denied_response()
        if denied:
            return denied

        partial = kwargs.pop("partial", False)
        faculty = self.get_object()

        with transaction.atomic():
            serializer = self.get_serializer(
                faculty,
                data=request.data,
                partial=partial,
            )
            serializer.is_valid(raise_exception=True)
            faculty = serializer.save()

            if faculty.user_id:
                user = faculty.user
                changed_fields = []

                if user.first_name != faculty.first_name:
                    user.first_name = faculty.first_name
                    changed_fields.append("first_name")

                if user.last_name != faculty.last_name:
                    user.last_name = faculty.last_name
                    changed_fields.append("last_name")

                if changed_fields:
                    user.save(update_fields=changed_fields)

                profile = UserProfile.objects.filter(user=user).first()

                if profile and profile.mobile != faculty.mobile:
                    profile.mobile = faculty.mobile
                    profile.save(update_fields=["mobile"])

                if not faculty.is_active:
                    if user.is_active:
                        user.is_active = False
                        user.save(update_fields=["is_active"])

                    if profile and profile.is_active:
                        profile.is_active = False
                        profile.save(update_fields=["is_active"])

        return Response(self.get_serializer(faculty).data)

    def partial_update(self, request, *args, **kwargs):
        kwargs["partial"] = True
        return self.update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        denied = self.manager_denied_response()
        if denied:
            return denied

        with transaction.atomic():
            faculty = self.get_object()
            faculty.is_active = False
            faculty.save(update_fields=["is_active"])

            if faculty.user_id:
                user = faculty.user

                if user.is_active:
                    user.is_active = False
                    user.save(update_fields=["is_active"])

                profile = UserProfile.objects.filter(user=user).first()

                if profile and profile.is_active:
                    profile.is_active = False
                    profile.save(update_fields=["is_active"])

        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=True,
        methods=["post"],
        url_path="link-existing-login",
    )
    def link_existing_login(self, request, pk=None):
        denied = self.manager_denied_response()
        if denied:
            return denied

        username = str(request.data.get("username", "")).strip()
        employee_id = str(request.data.get("employee_id", "")).strip()

        if not username:
            return Response(
                {"detail": "Username is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not employee_id:
            return Response(
                {"detail": "Employee ID is required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            faculty = (
                Faculty.objects.select_for_update()
                .filter(pk=pk)
                .first()
            )

            if faculty is None:
                return Response(
                    {"detail": "Faculty record not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            if employee_id != faculty.employee_id:
                return Response(
                    {"detail": "Employee ID does not match."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if not faculty.is_active:
                return Response(
                    {"detail": "Faculty record is inactive."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if faculty.user_id:
                return Response(
                    {
                        "detail": "Faculty record already has a linked login.",
                        "linked_username": faculty.user.username,
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            matching_users = User.objects.filter(username__iexact=username)

            if matching_users.count() != 1:
                return Response(
                    {"detail": "Login account not found or username is ambiguous."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            user = matching_users.first()
            user = User.objects.select_for_update().get(pk=user.pk)

            if not user.is_active:
                return Response(
                    {"detail": "Login account is inactive."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            profile = UserProfile.objects.filter(
                user=user,
                is_active=True,
                role__in=[
                    UserProfile.Role.FACULTY,
                    UserProfile.Role.RELIEVER,
                ],
            ).first()

            if profile is None:
                return Response(
                    {
                        "detail": (
                            "Account must have an active Faculty "
                            "or Reliever profile."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            if Faculty.objects.filter(user=user).exclude(pk=faculty.pk).exists():
                return Response(
                    {
                        "detail": (
                            "This login is already linked to another "
                            "faculty record."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

            faculty.user = user
            faculty.save(update_fields=["user"])

        return Response(
            {
                "detail": "Existing login linked successfully.",
                "faculty_id": faculty.pk,
                "employee_id": faculty.employee_id,
                "linked_username": user.username,
                "role": profile.role,
            },
            status=status.HTTP_200_OK,
        )
