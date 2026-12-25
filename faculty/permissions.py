
from rest_framework.permissions import BasePermission

from accounts.models import UserProfile


class IsAdminOrExamCoordinator(BasePermission):
    message = "Only Admin or Exam Coordinator can manage faculty records."

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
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
