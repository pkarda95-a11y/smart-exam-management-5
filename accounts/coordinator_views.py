from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .serializers import DirectorManagedAccountCreateSerializer
from .models import CoordinatorAssignment, UserProfile


User = get_user_model()


class DirectorManagedAccountAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @staticmethod
    def has_director_role(user):
        return UserProfile.objects.filter(
            user=user,
            role=UserProfile.Role.DIRECTOR,
            is_active=True,
        ).exists()

    def post(self, request):
        if not self.has_director_role(request.user):
            return Response(
                {"detail": "Only the Director can create these accounts."},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = DirectorManagedAccountCreateSerializer(
            data=request.data
        )
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            user = serializer.save()
        return Response(
            {
                "message": f"{user.profile.get_role_display()} account created.",
                "id": user.pk,
                "username": user.username,
                "role": user.profile.role,
                "name": f"{user.first_name} {user.last_name}".strip(),
                "email": user.email,
            },
            status=status.HTTP_201_CREATED,
        )


class DirectorCoordinatorAssignmentAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def has_director_role(self, user):
        try:
            return user.profile.role == UserProfile.Role.DIRECTOR
        except UserProfile.DoesNotExist:
            return False

    def get(self, request):
        if not self.has_director_role(request.user):
            return Response(
                {"detail": "Only the Director can manage coordinator assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )

        coordinators = User.objects.filter(
            profile__role__in=[
                UserProfile.Role.ADMIN,
                UserProfile.Role.EXAM_COORDINATOR,
            ],
            profile__is_active=True,
            is_active=True,
        ).select_related("profile").order_by(
            "profile__role",
            "first_name",
            "last_name",
            "username",
        )
        assignment = CoordinatorAssignment.objects.filter(
            assignment_type="EXAM_COORDINATOR",
        ).select_related("user").first()

        return Response({
            "coordinators": [
                {
                    "id": user.id,
                    "username": user.username,
                    "name": (
                        f"{user.first_name} {user.last_name}".strip()
                        or user.username
                    ),
                    "email": user.email,
                    "role": user.profile.role,
                }
                for user in coordinators
            ],
            "assigned_coordinator": (
                {
                    "id": assignment.user_id,
                    "username": assignment.user.username,
                    "name": (
                        f"{assignment.user.first_name} "
                        f"{assignment.user.last_name}".strip()
                        or assignment.user.username
                    ),
                    "role": assignment.user.profile.role,
                }
                if assignment
                else None
            ),
        })

    def put(self, request):
        if not self.has_director_role(request.user):
            return Response(
                {"detail": "Only the Director can manage coordinator assignments."},
                status=status.HTTP_403_FORBIDDEN,
            )

        coordinator_id = request.data.get("coordinator_id")
        try:
            coordinator = User.objects.get(
                pk=coordinator_id,
                is_active=True,
                profile__role__in=[
                    UserProfile.Role.ADMIN,
                    UserProfile.Role.EXAM_COORDINATOR,
                ],
                profile__is_active=True,
            )
        except (User.DoesNotExist, TypeError, ValueError):
            return Response(
                {"coordinator_id": "Select an active Admin or Exam Coordinator."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            assignment, _created = CoordinatorAssignment.objects.update_or_create(
                assignment_type="EXAM_COORDINATOR",
                defaults={
                    "user": coordinator,
                    "assigned_by": request.user,
                },
            )
        return Response({
            "message": "Admin / Exam Coordinator assignment saved.",
            "assigned_coordinator": {
                "id": assignment.user_id,
                "username": coordinator.username,
                "name": (
                    f"{coordinator.first_name} {coordinator.last_name}".strip()
                    or coordinator.username
                ),
                "role": coordinator.profile.role,
            },
        })
