from django.test import TestCase

# Create your tests here.


# --- Security: rate limits and headers ----------------------------------------
from django.contrib.auth import get_user_model  # noqa: E402
from django.core import mail  # noqa: E402
from django.core.cache import cache  # noqa: E402
from django.urls import reverse  # noqa: E402


class LoginThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="client@example.com", email="client@example.com", password="Correct-horse-9")

    def _login(self, password, ip="10.0.0.1"):
        return self.client.post(reverse("login"),
                                {"username": "client@example.com", "password": password},
                                REMOTE_ADDR=ip)

    def test_five_wrong_passwords_lock_the_account_for_a_while(self):
        for _ in range(5):
            self.assertEqual(self._login("wrong").status_code, 200)
        resp = self._login("Correct-horse-9")           # right password, but locked
        self.assertContains(resp, "Too many sign-in attempts")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lock_also_applies_from_another_address(self):
        for i in range(5):
            self._login("wrong", ip=f"10.0.0.{i}")
        self.assertContains(self._login("Correct-horse-9", ip="10.9.9.9"), "Too many sign-in attempts")

    def test_successful_login_clears_the_count(self):
        for _ in range(4):
            self._login("wrong")
        self.assertEqual(self._login("Correct-horse-9").status_code, 302)
        self.client.logout()
        for _ in range(4):
            self._login("wrong")
        self.assertEqual(self._login("Correct-horse-9").status_code, 302)

    def test_same_message_for_unknown_email(self):
        for _ in range(5):
            self.client.post(reverse("login"), {"username": "nobody@example.com", "password": "x"})
        resp = self.client.post(reverse("login"), {"username": "nobody@example.com", "password": "x"})
        self.assertContains(resp, "Too many sign-in attempts")

    def test_admin_login_is_throttled_too(self):
        from django.conf import settings
        url = "/" + settings.ADMIN_URL + "login/"
        for _ in range(5):
            self.client.post(url, {"username": "client@example.com", "password": "wrong"})
        resp = self.client.post(url, {"username": "client@example.com", "password": "wrong"})
        self.assertContains(resp, "Too many sign-in attempts")


class PasswordResetThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        get_user_model().objects.create_user(username="client@example.com", email="client@example.com", password="Correct-horse-9")

    def test_at_most_three_reset_emails_an_hour(self):
        for _ in range(6):
            resp = self.client.post(reverse("password_reset"), {"email": "client@example.com"})
            self.assertEqual(resp.status_code, 302)   # always looks the same
        self.assertEqual(len(mail.outbox), 3)


class SecurityHeaderTests(TestCase):
    def test_headers_on_public_page(self):
        resp = self.client.get("/")
        self.assertIn("frame-ancestors 'none'", resp["Content-Security-Policy"])
        self.assertIn("camera=()", resp["Permissions-Policy"])
        self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
        self.assertEqual(resp["Referrer-Policy"], "strict-origin-when-cross-origin")

    def test_signed_in_pages_are_not_cached(self):
        user = get_user_model().objects.create_user(username="c2@example.com", email="c2@example.com", password="Correct-horse-9")
        self.client.force_login(user)
        resp = self.client.get(reverse("accounts:home"))
        self.assertIn("no-store", resp.get("Cache-Control", ""))
