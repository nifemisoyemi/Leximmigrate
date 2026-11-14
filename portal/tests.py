"""
portal/tests.py — the Forms library page (portal:forms).

Run:  python manage.py test portal -v 2
"""

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from cases.models import Payment
from catalog.models import OfficialForm, Package, Tier
from checkout.views import _fulfill


class FormsLibraryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog")
        call_command("seed_document_categories")
        call_command("seed_official_forms")
        cls.diy = Package.objects.get(tier__level=Tier.Level.DIY)
        cls.full = Package.objects.get(tier__level=Tier.Level.FULL_SERVICE)

    def login_client(self, package=None, email="client@example.com"):
        """Create a user; if a package is given, give them a paid case through
        the real fulfillment path. Then log them in."""
        user = User.objects.create_user(username=email, email=email, password="Str0ng!Pass")
        if package:
            payment = Payment.objects.create(
                user=user, package=package, amount_cents=package.price_cents,
                stripe_checkout_session_id=f"cs_test_{user.pk}_{package.tier.level}",
            )
            _fulfill({
                "id": payment.stripe_checkout_session_id,
                "payment_status": "paid",
                "payment_intent": "pi_test",
            })
        self.client.force_login(user)
        return user

    def test_seed_creates_nine_forms_and_is_idempotent(self):
        self.assertEqual(OfficialForm.objects.count(), 9)
        call_command("seed_official_forms")
        self.assertEqual(OfficialForm.objects.count(), 9)

    def test_every_form_links_to_uscis(self):
        for form in OfficialForm.objects.all():
            self.assertTrue(form.url.startswith("https://www.uscis.gov/"), form.code)

    def test_logged_out_visitor_is_sent_to_login(self):
        response = self.client.get(reverse("portal:forms"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_user_without_a_case_is_redirected(self):
        self.login_client(package=None)
        response = self.client.get(reverse("portal:forms"))
        self.assertEqual(response.status_code, 302)

    def test_diy_client_sees_every_form_with_its_link(self):
        self.login_client(self.diy)
        response = self.client.get(reverse("portal:forms"))
        self.assertEqual(response.status_code, 200)
        for form in OfficialForm.objects.all():
            self.assertContains(response, f"Get Form {form.code} from USCIS")
            self.assertContains(response, form.url)
        self.assertNotContains(response, "Your attorney prepares and files these forms")

    def test_full_service_client_is_told_the_attorney_files(self):
        self.login_client(self.full)
        response = self.client.get(reverse("portal:forms"))
        self.assertContains(response, "Your attorney prepares and files these forms")

    def test_inactive_form_is_hidden(self):
        OfficialForm.objects.filter(code="N-336").update(is_active=False)
        self.login_client(self.diy)
        response = self.client.get(reverse("portal:forms"))
        self.assertNotContains(response, "Get Form N-336 from USCIS")

    def test_forms_page_is_open_before_the_application_step_unlocks(self):
        """A brand-new case (only step 1 open) can still read the Forms page."""
        self.login_client(self.diy)
        self.assertEqual(self.client.get(reverse("portal:forms")).status_code, 200)

    def test_sidebar_links_to_forms(self):
        self.login_client(self.diy)
        response = self.client.get(reverse("portal:dashboard"))
        self.assertContains(response, reverse("portal:forms"))
