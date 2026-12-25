from unittest.mock import patch

from django.db import OperationalError
from django.test import SimpleTestCase
from django.urls import reverse


class HealthCheckTests(SimpleTestCase):
    @patch("config.health.connection.ensure_connection")
    def test_health_check_reports_ready_database(self, ensure_connection):
        response = self.client.get(reverse("health-check"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"status": "ok", "database": "ok"},
        )
        ensure_connection.assert_called_once_with()

    @patch(
        "config.health.connection.ensure_connection",
        side_effect=OperationalError("database unavailable"),
    )
    def test_health_check_reports_database_unavailable(self, _ensure_connection):
        response = self.client.get(reverse("health-check"))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"status": "unavailable", "database": "unavailable"},
        )

    def test_health_check_rejects_non_get_requests(self):
        response = self.client.post(reverse("health-check"))

        self.assertEqual(response.status_code, 405)
