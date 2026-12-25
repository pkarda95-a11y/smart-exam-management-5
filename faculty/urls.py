
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from faculty.views import FacultyViewSet
from faculty.import_views import FacultyExcelImportAPIView


router = DefaultRouter()
router.register(
    "faculty",
    FacultyViewSet,
    basename="faculty",
)


urlpatterns = [
    path(
        "import-excel/",
        FacultyExcelImportAPIView.as_view(),
        name="faculty-import-excel",
    ),
    path(
        "",
        include(router.urls),
    ),
]
