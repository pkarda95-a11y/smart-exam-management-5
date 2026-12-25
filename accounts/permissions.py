from rest_framework.permissions import BasePermission, SAFE_METHODS

from .models import UserProfile


EXAM_MANAGEMENT_ROLES = {
    UserProfile.Role.ADMIN,
    UserProfile.Role.DIRECTOR,
    UserProfile.Role.EXAM_COORDINATOR,
}
EXAM_OPERATOR_ROLES = {
    UserProfile.Role.ADMIN,
    UserProfile.Role.EXAM_COORDINATOR,
}


def get_active_role(user):
    if not user or not user.is_authenticated:
        return None
    if user.is_superuser or user.is_staff:
        return "STAFF"
    return UserProfile.objects.filter(
        user=user,
        is_active=True,
    ).values_list("role", flat=True).first()


class IsExamManagementRole(BasePermission):
    message = "Admin, Director, or Exam Coordinator access is required."

    def has_permission(self, request, view):
        role = get_active_role(request.user)
        return role == "STAFF" or role in EXAM_MANAGEMENT_ROLES


class IsExamOperatorOrReadOnly(BasePermission):
    message = "Only Admin or Exam Coordinator can change exam data."

    def has_permission(self, request, view):
        role = get_active_role(request.user)
        if role == "STAFF":
            return True
        if request.method in SAFE_METHODS:
            return bool(role)
        return role in EXAM_OPERATOR_ROLES


class IsExamOperator(BasePermission):
    message = "Only Admin or Exam Coordinator can manage exam data."

    def has_permission(self, request, view):
        role = get_active_role(request.user)
        return role == "STAFF" or role in EXAM_OPERATOR_ROLES


class IsExamManagementReadOnly(BasePermission):
    message = "Only Admin, Director, or Exam Coordinator can access this data."

    def has_permission(self, request, view):
        role = get_active_role(request.user)
        if role == "STAFF":
            return True
        if request.method in SAFE_METHODS:
            return role in EXAM_MANAGEMENT_ROLES
        return role in EXAM_OPERATOR_ROLES


class IsSeatAllocationViewer(BasePermission):
    message = "An active exam-management, student, or faculty account is required."

    def has_permission(self, request, view):
        role = get_active_role(request.user)
        return role == "STAFF" or role in (
            *EXAM_MANAGEMENT_ROLES,
            UserProfile.Role.STUDENT,
            UserProfile.Role.FACULTY,
            UserProfile.Role.RELIEVER,
        )
