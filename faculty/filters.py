
import django_filters

from .models import Faculty


class FacultyFilter(django_filters.FilterSet):
    department = django_filters.NumberFilter(
        field_name="department_id",
    )

    is_active = django_filters.BooleanFilter(
        field_name="is_active",
    )

    employee_id = django_filters.CharFilter(
        field_name="employee_id",
        lookup_expr="icontains",
    )

    name = django_filters.CharFilter(
        method="filter_name",
    )

    def filter_name(self, queryset, name, value):
        return queryset.filter(
            first_name__icontains=value,
        ) | queryset.filter(
            last_name__icontains=value,
        )

    class Meta:
        model = Faculty
        fields = [
            "department",
            "is_active",
            "employee_id",
        ]
