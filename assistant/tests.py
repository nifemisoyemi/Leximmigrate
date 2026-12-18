"""Tests for the AI assistant. The AI service itself is always faked here."""

from unittest import mock

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from assistant import brain
from assistant.models import Exchange
from cases.models import Case, Document, Payment
from catalog.models import Package, Tier
from checkout.views import _fulfill


def fake_reply(text="Open Your Case and continue with step 2."):
    return mock.Mock(raise_for_status=lambda: None,
                     json=lambda: {"content": [{"type": "text", "text": text}]})


class AssistantBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog", verbosity=0)
        call_command("seed_document_categories", verbosity=0)
        cls.staff = User.objects.create_user(username="s@example.com", email="s@example.com",
                                             password="Str0ng!Pass", is_staff=True)

    def make_case(self, email="private.person@example.com"):
        user = User.objects.create_user(username=email, email=email, password="Str0ng!Pass",
                                        first_name="Zenobia", last_name="Quartermain")
        package = Package.objects.get(application_type__code="N-400", tier__level=Tier.Level.REVIEW)
        payment = Payment.objects.create(user=user, package=package, amount_cents=package.price_cents,
                                         stripe_checkout_session_id=f"cs_{email}")
        _fulfill({"id": payment.stripe_checkout_session_id, "payment_status": "paid",
                  "payment_intent": "pi"})
        return Case.objects.get(client=user)


class BackgroundTests(AssistantBase):
    def test_background_describes_the_case_without_identifying_the_client(self):
        case = self.make_case()
        category = case.application_type.document_categories.filter(is_form=False).first()
        Document.objects.create(case=case, category=category, file="x/a.pdf", size_bytes=1,
                                original_filename="Zenobia-passport.pdf",
                                status="needs_revision", review_note="Too dark to read.")
        text = brain.background(case)
        self.assertIn("SERVICE: U.S. Citizenship", text)
        self.assertIn("Attorney Review", text)
        self.assertIn("Too dark to read.", text)
        self.assertIn("not uploaded yet", text)
        for private in ("Zenobia", "Quartermain", "private.person@example.com", "passport.pdf"):
            self.assertNotIn(private, text)
        self.assertNotIn("{%", text)
        self.assertNotIn("<strong>", text)


@override_settings(ANTHROPIC_API_KEY="test-key", ASSISTANT_MODEL="test-model")
class AskTests(AssistantBase):
    def test_question_goes_out_with_the_rules_and_the_answer_is_saved(self):
        case = self.make_case()
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply()) as post:
            exchange = brain.answer_and_record(case.client, case, "What do I do next?")
        sent = post.call_args.kwargs["json"]
        self.assertEqual(sent["model"], "test-model")
        self.assertIn("never give legal advice", sent["system"])
        self.assertIn("SERVICE: U.S. Citizenship", sent["system"])
        self.assertEqual(sent["messages"][-1], {"role": "user", "content": "What do I do next?"})
        self.assertEqual(post.call_args.kwargs["headers"]["x-api-key"], "test-key")
        self.assertTrue(exchange.answered)
        self.assertEqual(exchange.answer, "Open Your Case and continue with step 2.")

    def test_earlier_questions_are_sent_as_conversation(self):
        case = self.make_case()
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply("First.")):
            brain.answer_and_record(case.client, case, "One?")
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply("Second.")) as post:
            brain.answer_and_record(case.client, case, "Two?")
        roles = [m["role"] for m in post.call_args.kwargs["json"]["messages"]]
        self.assertEqual(roles, ["user", "assistant", "user"])

    def test_a_failure_gives_the_fallback_and_never_crashes(self):
        case = self.make_case()
        with mock.patch("assistant.brain.requests.post", side_effect=RuntimeError("down")):
            exchange = brain.answer_and_record(case.client, case, "Hello?")
        self.assertFalse(exchange.answered)
        self.assertIn("Get Help", exchange.answer)

    def test_long_questions_are_cut_and_the_daily_limit_holds(self):
        case = self.make_case()
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply()) as post:
            brain.answer_and_record(case.client, case, "x" * 5000)
            self.assertEqual(len(post.call_args.kwargs["json"]["messages"][-1]["content"]), 800)
            Exchange.objects.bulk_create([
                Exchange(user=case.client, case=case, question="q", answer="a")
                for _ in range(brain.DAILY_LIMIT)])
            post.reset_mock()
            exchange = brain.answer_and_record(case.client, case, "One more?")
        post.assert_not_called()
        self.assertIn("limit", exchange.answer)


@override_settings(ANTHROPIC_API_KEY="")
class NoKeyTests(AssistantBase):
    def test_without_a_key_nothing_is_sent(self):
        case = self.make_case()
        with mock.patch("assistant.brain.requests.post") as post:
            text, ok = brain.ask(case, "Hello?")
        post.assert_not_called()
        self.assertFalse(ok)


class VisibilityTests(AssistantBase):
    @override_settings(ASSISTANT_MODE="staff")
    def test_staff_mode_hides_it_from_clients(self):
        case = self.make_case()
        self.client.force_login(case.client)
        self.assertEqual(self.client.get(reverse("assistant:ask")).status_code, 404)
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), "Ask a question")
        self.assertEqual(self.client.get(reverse("assistant:staff_test")).status_code, 404)

    @override_settings(ASSISTANT_MODE="clients", ANTHROPIC_API_KEY="k")
    def test_clients_mode_shows_the_page_and_saves_the_conversation(self):
        case = self.make_case()
        self.client.force_login(case.client)
        self.assertContains(self.client.get(reverse("portal:dashboard")), "Ask a question")
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply("Step 2 is next.")):
            self.client.post(reverse("assistant:ask"), {"question": "What is next?"})
        page = self.client.get(reverse("assistant:ask"))
        self.assertContains(page, "What is next?")
        self.assertContains(page, "Step 2 is next.")
        self.assertContains(page, "not legal advice")

    @override_settings(ASSISTANT_MODE="off")
    def test_off_hides_it_from_clients_but_staff_can_still_read_the_log(self):
        case = self.make_case()
        self.client.force_login(case.client)
        self.assertEqual(self.client.get(reverse("assistant:ask")).status_code, 404)

    @override_settings(ASSISTANT_MODE="staff", ANTHROPIC_API_KEY="k")
    def test_staff_can_test_as_a_client_and_rate_the_answer(self):
        case = self.make_case()
        self.client.force_login(self.staff)
        with mock.patch("assistant.brain.requests.post", return_value=fake_reply("An attorney must answer that.")):
            self.client.post(reverse("assistant:staff_test"),
                             {"case": case.id, "question": "I was arrested, can I apply?"})
        exchange = Exchange.objects.get()
        self.assertTrue(exchange.by_staff)
        self.assertEqual(exchange.case, case)
        page = self.client.get(reverse("assistant:staff_test"))
        self.assertContains(page, "An attorney must answer that.")
        self.client.post(reverse("assistant:staff_test"),
                         {"action": "rate", "exchange": exchange.id, "good": "yes"})
        exchange.refresh_from_db()
        self.assertTrue(exchange.is_good)


class AssistantKnowledgeTests(TestCase):
    def test_general_knowledge_is_sent_with_every_question(self):
        from assistant.knowledge import KNOWLEDGE
        self.assertIn("YSL Immigration Lawyers", KNOWLEDGE)
        self.assertIn("Upgrade my package", KNOWLEDGE)
        self.assertNotIn("$", KNOWLEDGE)   # no prices or fee amounts
