from django.contrib import admin
from django.urls import include, path
from .health import health_check

urlpatterns = [
    path("health/", health_check, name="health-check"),
    path("django-admin/", admin.site.urls),
    path("api/auth/", include("accounts.urls")),
    path("api/students/", include("students.urls")),
    path("api/faculty/", include("faculty.urls")),
    path("api/locations/", include("locations.urls")),
    path("api/examinations/", include("examinations.urls")),
    path("api/allocation/", include("allocation.urls")),
    path("api/duty-management/", include("duty_management.urls")),
    path("api/notifications/", include("notifications.urls")),
    path("api/reports/", include("reports.urls")),
    path("api/notices/", include("notices.urls")),
    path("api/admin-panel/", include("admin_panel.urls")),
]