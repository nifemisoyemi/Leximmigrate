"""
portal/tests.py — the Forms library page (portal:forms) and the filing
packet's how-to-file PDF guide (portal/packet_guide.py).

Run:  python manage.py test portal -v 2
"""

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

import io
import tempfile
import zipfile

from django.core.files.base import ContentFile

from accounts.models import User
from cases import services
from cases.models import Case, Document, Payment
from catalog.models import DocumentCategory
from portal import packet_guide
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
            # One click to the blank form itself; the address change has no
            # PDF to fill out, so it links to the online page instead.
            if form.pdf_url:
                self.assertContains(response, f"Download Form {form.code}")
                self.assertContains(response, form.pdf_url)
            else:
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
        self.assertNotContains(response, "Download Form N-336")

    def test_forms_page_is_open_before_the_application_step_unlocks(self):
        """A brand-new case (only step 1 open) can still read the Forms page."""
        self.login_client(self.diy)
        self.assertEqual(self.client.get(reverse("portal:forms")).status_code, 200)

    def test_sidebar_links_to_forms(self):
        self.login_client(self.diy)
        response = self.client.get(reverse("portal:dashboard"))
        self.assertContains(response, reverse("portal:forms"))


# Test uploads go to a throwaway folder, never into the real media/ folder.
@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class PacketGuideTests(TestCase):
    """The how-to-file PDF: right instructions for each situation, and the ZIP
    carries it on top."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog")
        call_command("seed_document_categories")
        cls.diy = Package.objects.get(tier__level=Tier.Level.DIY)
        cls.full = Package.objects.get(tier__level=Tier.Level.FULL_SERVICE)

    def make_case(self, package, email="client@example.com"):
        user = User.objects.create_user(
            username=email, email=email, password="Str0ng!Pass",
            first_name="Maria", last_name="Lopez",
        )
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
        return Case.objects.get(client=user)

    def add_doc(self, case, form_code=None, order=None, filename="file.pdf"):
        lookup = {"form_code": form_code} if form_code else {"order": order}
        category = DocumentCategory.objects.get(application_type=case.application_type, **lookup)
        return Document.objects.create(
            case=case, category=category, file=ContentFile(b"%PDF-1.4 test", name=filename),
            original_filename=filename, size_bytes=13,
        )

    def test_default_mode_is_online(self):
        case = self.make_case(self.diy)
        self.assertEqual(packet_guide.filing_mode(case), packet_guide.MODE_ONLINE)

    def test_fee_waiver_means_file_by_mail(self):
        case = self.make_case(self.diy)
        case.applicable_categories.add(
            DocumentCategory.objects.get(application_type=case.application_type, form_code="I-912"))
        self.assertEqual(packet_guide.filing_mode(case), packet_guide.MODE_MAIL)

    def test_full_service_means_attorney_files(self):
        case = self.make_case(self.full)
        self.assertEqual(packet_guide.filing_mode(case), packet_guide.MODE_ATTORNEY)

    def test_guide_is_a_pdf_in_every_mode(self):
        for package, email in ((self.diy, "a@example.com"), (self.full, "b@example.com")):
            case = self.make_case(package, email=email)
            self.assertTrue(packet_guide.build_guide_pdf(case).startswith(b"%PDF"))
        mail_case = self.make_case(self.diy, email="c@example.com")
        mail_case.applicable_categories.add(
            DocumentCategory.objects.get(application_type=mail_case.application_type, form_code="I-912"))
        self.assertTrue(packet_guide.build_guide_pdf(mail_case).startswith(b"%PDF"))

    def test_entries_put_forms_first_and_skip_rejected(self):
        case = self.make_case(self.diy)
        self.add_doc(case, order=1, filename="green-card.pdf")
        self.add_doc(case, form_code="N-400", filename="n400.pdf")
        rejected = self.add_doc(case, order=1, filename="blurry.pdf")
        rejected.status = Document.Status.REJECTED
        rejected.save()
        paths = [e["path"] for e in packet_guide.packet_entries(case)]
        self.assertEqual(len(paths), 2)
        self.assertTrue(paths[0].startswith(packet_guide.APPLICATION_FOLDER + "/"))
        self.assertTrue(paths[1].startswith(packet_guide.DOCUMENTS_FOLDER + "/"))

    def test_zip_has_guide_on_top_and_every_file(self):
        case = self.make_case(self.diy)
        self.add_doc(case, form_code="N-400", filename="n400.pdf")
        self.add_doc(case, order=1, filename="green-card.pdf")
        services.self_certify(case)
        response = self.client.get(reverse("portal:packet_zip"))
        self.assertEqual(response.status_code, 200)
        names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
        self.assertEqual(names[0], packet_guide.GUIDE_FILENAME)
        self.assertEqual(len(names), 3)
        self.assertFalse(any(name.endswith(".txt") for name in names))

    def test_guide_page_needs_a_ready_packet(self):
        self.make_case(self.diy)
        response = self.client.get(reverse("portal:packet_guide"))
        self.assertEqual(response.status_code, 302)

    def test_guide_page_serves_pdf_when_packet_ready(self):
        case = self.make_case(self.diy)
        self.add_doc(case, form_code="N-400", filename="n400.pdf")
        self.add_doc(case, order=1, filename="green-card.pdf")
        services.self_certify(case)
        response = self.client.get(reverse("portal:packet_guide"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class PrivateDocumentTests(PacketGuideTests):
    """Client documents are only reachable through the checked view."""

    def test_owner_can_open_others_cannot(self):
        case = self.make_case(self.diy)
        doc = self.add_doc(case, order=1)
        self.assertRegex(doc.file.name, r"^case_documents/\d+/[0-9a-f]{32}\.pdf$")
        own = self.client.get(doc.download_url)
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own["Cache-Control"], "private, no-store")
        self.assertEqual(own["X-Content-Type-Options"], "nosniff")
        self.client.logout()
        self.assertEqual(self.client.get(doc.download_url).status_code, 302)   # to login
        self.make_case(self.diy, email="other@example.com")
        self.assertEqual(self.client.get(doc.download_url).status_code, 404)

    def test_staff_can_open_any_document(self):
        case = self.make_case(self.diy)
        doc = self.add_doc(case, order=1)
        staff = User.objects.create_user(username="s@example.com", email="s@example.com",
                                         password="Str0ng!Pass", is_staff=True)
        self.client.force_login(staff)
        self.assertEqual(self.client.get(doc.download_url).status_code, 200)

    def test_media_folder_is_not_served(self):
        case = self.make_case(self.diy)
        doc = self.add_doc(case, order=1)
        self.assertEqual(self.client.get("/media/" + doc.file.name).status_code, 404)

    @override_settings(PROTECTED_MEDIA_X_ACCEL=True)
    def test_production_hands_the_file_to_nginx(self):
        case = self.make_case(self.diy)
        doc = self.add_doc(case, order=1)
        resp = self.client.get(doc.download_url)
        self.assertEqual(resp["X-Accel-Redirect"], "/protected-media/" + doc.file.name)

    def test_a_renamed_non_pdf_is_refused(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from portal.views import _validate_upload
        case = self.make_case(self.diy)
        category = DocumentCategory.objects.filter(application_type=case.application_type,
                                                   is_required=True).first()
        fake = SimpleUploadedFile("passport.pdf", b"<html><script>alert(1)</script>", content_type="application/pdf")
        self.assertIn("doesn't look like", _validate_upload(category, fake, set()))
        real = SimpleUploadedFile("passport.pdf", b"%PDF-1.4 ok", content_type="application/pdf")
        self.assertEqual(_validate_upload(category, real, set()), "")
