"""Tests for the staff review screen."""

import tempfile

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from cases import services
from cases.models import Case, Document, Message, Payment
from catalog.models import ApplicationType, Package, Tier
from checkout.views import _fulfill


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-staff-media-"))
class StaffBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog", verbosity=0)
        call_command("seed_document_categories", verbosity=0)
        call_command("seed_foia", verbosity=0)
        cls.staff = User.objects.create_user(username="staff@example.com", email="staff@example.com",
                                             password="Str0ng!Pass", first_name="Sam", is_staff=True)

    def make_case(self, code="N-400", level=Tier.Level.REVIEW, email="cli@example.com"):
        user = User.objects.create_user(username=email, email=email, password="Str0ng!Pass",
                                        first_name="Cleo", last_name="Diaz")
        package = Package.objects.filter(application_type__code=code, tier__level=level).first()
        payment = Payment.objects.create(user=user, package=package, amount_cents=package.price_cents,
                                         stripe_checkout_session_id=f"cs_{email}")
        for option in package.application_type.options.filter(is_addon=False)[:1]:
            payment.options.add(option)
        _fulfill({"id": payment.stripe_checkout_session_id, "payment_status": "paid",
                  "payment_intent": "pi"})
        return Case.objects.get(client=user)

    def submitted_case(self):
        """A case whose documents are waiting for attorney review."""
        case = self.make_case()
        for category in case.application_type.document_categories.filter(is_required=True):
            Document.objects.create(case=case, category=category, file="x/a.pdf", size_bytes=1,
                                    original_filename=f"{category.order}.pdf")
        case.steps.filter(template__order__lt=3).update(status="complete")
        gate = case.steps.get(template__is_document_gate=True)
        gate.status = "available"
        gate.save()
        services.submit_for_review(case)
        case.refresh_from_db()
        assert case.status == Case.Status.PENDING_REVIEW, case.status
        return case


class AccessTests(StaffBase):
    def test_clients_and_visitors_cannot_see_the_staff_screen(self):
        case = self.make_case()
        self.assertEqual(self.client.get(reverse("staff:queue")).status_code, 302)   # log in first
        self.client.force_login(case.client)
        self.assertEqual(self.client.get(reverse("staff:queue")).status_code, 404)
        self.assertEqual(self.client.get(reverse("staff:case", args=[case.id])).status_code, 404)

    def test_staff_land_on_the_queue_after_logging_in(self):
        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get(reverse("accounts:home")), reverse("staff:queue"))


class QueueTests(StaffBase):
    def test_queue_shows_what_is_waiting_for_review(self):
        case = self.submitted_case()
        self.make_case(email="idle@example.com")
        self.client.force_login(self.staff)
        page = self.client.get(reverse("staff:queue"))
        self.assertEqual([c.id for c in page.context["to_review"]], [case.id])
        self.assertContains(page, "Cleo Diaz")
        self.assertEqual(page.context["total"], 2)

    def test_search_by_email(self):
        self.make_case(email="findme@example.com")
        self.make_case(email="other@example.com")
        self.client.force_login(self.staff)
        page = self.client.get(reverse("staff:queue") + "?q=findme")
        self.assertEqual(len(page.context["everyone"]), 1)

    def test_records_request_waiting_on_our_team_is_listed(self):
        case = self.make_case(code="FOIA", level=Tier.Level.FLAT, email="foia@example.com")
        firm_step = next(s for s in case.steps.select_related("template").order_by("template__order")
                         if services.is_firm_step(case, s))
        case.steps.filter(template__order__lt=firm_step.template.order).update(status="complete")
        firm_step.status = "available"
        firm_step.save()
        self.client.force_login(self.staff)
        page = self.client.get(reverse("staff:queue"))
        self.assertEqual([c.id for c in page.context["our_turn"]], [case.id])
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]), {"action": "firm_done"})
        firm_step.refresh_from_db()
        self.assertEqual(firm_step.status, "complete")
        self.assertEqual(len(mail.outbox), 1)


class ReviewTests(StaffBase):
    def decisions(self, case, change=None, note=""):
        data = {}
        for doc in case.documents.all():
            data[f"decision_{doc.id}"] = "change" if change and doc.id == change.id else "approve"
            data[f"note_{doc.id}"] = note if change and doc.id == change.id else ""
        return data

    def test_approve_everything_opens_the_next_step_with_one_email(self):
        case = self.submitted_case()
        self.client.force_login(self.staff)
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]),
                         dict(self.decisions(case), action="approve"))
        case.refresh_from_db()
        self.assertEqual(case.status, Case.Status.ACTIVE)
        self.assertFalse(case.documents.exclude(status="approved").exists())
        self.assertEqual(case.documents.first().reviewed_by, self.staff)
        self.assertEqual(len(mail.outbox), 1)

    def test_send_back_marks_documents_reopens_the_checklist_and_emails_once(self):
        case = self.submitted_case()
        bad = case.documents.first()
        self.client.force_login(self.staff)
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]),
                         dict(self.decisions(case, bad, "Too blurry to read."), action="send_back"))
        case.refresh_from_db()
        bad.refresh_from_db()
        self.assertEqual(case.status, Case.Status.GATHERING)
        self.assertEqual((bad.status, bad.review_note), ("needs_revision", "Too blurry to read."))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Too blurry to read.", case.messages.order_by("-created_at").first().body)
        page = self.client.get(reverse("staff:queue"))
        self.assertEqual([c.id for c in page.context["with_client"]], [case.id])

    def test_send_back_needs_a_note_and_at_least_one_document(self):
        case = self.submitted_case()
        bad = case.documents.first()
        self.client.force_login(self.staff)
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]),
                         dict(self.decisions(case, bad, ""), action="send_back"))
        self.client.post(reverse("staff:case", args=[case.id]),
                         dict(self.decisions(case), action="send_back"))
        case.refresh_from_db()
        self.assertEqual(case.status, Case.Status.PENDING_REVIEW)
        self.assertEqual(len(mail.outbox), 0)

    def test_approve_is_refused_while_something_is_marked_needs_changes(self):
        case = self.submitted_case()
        bad = case.documents.first()
        self.client.force_login(self.staff)
        self.client.post(reverse("staff:case", args=[case.id]),
                         dict(self.decisions(case, bad, "Fix this."), action="approve"))
        case.refresh_from_db()
        self.assertEqual(case.status, Case.Status.PENDING_REVIEW)

    def test_a_client_cannot_post_staff_actions(self):
        case = self.submitted_case()
        self.client.force_login(case.client)
        response = self.client.post(reverse("staff:case", args=[case.id]), {"action": "approve"})
        self.assertEqual(response.status_code, 404)
        case.refresh_from_db()
        self.assertEqual(case.status, Case.Status.PENDING_REVIEW)


class MessageAndFileTests(StaffBase):
    def test_staff_can_message_the_client(self):
        case = self.make_case()
        self.client.force_login(self.staff)
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]),
                         {"action": "message", "subject": "Quick question", "body": "Please call us."})
        message = case.messages.get(subject="Quick question")
        self.assertEqual((message.kind, message.sender), (Message.Kind.ATTORNEY, self.staff))
        self.assertEqual(len(mail.outbox), 1)

    def test_staff_can_add_a_file_for_a_records_client(self):
        case = self.make_case(code="FOIA", level=Tier.Level.FLAT, email="rec@example.com")
        category = case.application_type.document_categories.filter(is_firm_provided=True).first()
        self.client.force_login(self.staff)
        mail.outbox.clear()
        self.client.post(reverse("staff:case", args=[case.id]), {
            "action": "upload", "category": category.id,
            "file": SimpleUploadedFile("records.pdf", b"%PDF-1.4 test", content_type="application/pdf"),
        })
        document = case.documents.get(category=category)
        self.assertEqual(document.original_filename, "records.pdf")
        self.assertEqual(len(mail.outbox), 1)
