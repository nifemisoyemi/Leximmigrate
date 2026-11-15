"""
catalog/tests.py — more than one application on the platform.

Covers the second application (I-90, renew or replace a green card) end to
end, and checks that it never leaks into the first (N-400, citizenship):
the "Start here" chooser, the public Applications pages, the I-90 eligibility
questions, package recommendation, checkout, case creation, the portal pages,
and the how-to-file PDF.

Run:  python manage.py test catalog -v 2
"""

import tempfile

from django.core.files.base import ContentFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from cases import services
from cases.models import Case, Document, Lead, Payment
from catalog.models import (
    ApplicationType, DocumentCategory, OfficialForm, Package, Question,
    Questionnaire, Tier, WorkflowStepTemplate,
)
from checkout.views import _fulfill
from portal import packet_guide
from quiz.views import SESSION_KEY

# Answers for a simple I-90 renewal: (words in the question, option value).
I90_ANSWERS = [
    ("do you have a green card", "yes"),
    ("2-year card", "no"),
    ("why do you need a new card", "expiring"),
    ("trip", "no"),
    ("arrested", "no"),
    ("how much help", "diy"),
]


class TwoApplicationsBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog")
        call_command("seed_document_categories")
        call_command("seed_questionnaire_v2")
        call_command("seed_official_forms")
        call_command("seed_i90")
        cls.n400 = ApplicationType.objects.get(code="N-400")
        cls.i90 = ApplicationType.objects.get(code="I-90")

    # -- helpers --------------------------------------------------------------

    def take_i90_quiz(self, overrides=None):
        """Answer the I-90 questions. Returns after the last answer (or the
        stop). `overrides` replaces answers by question keyword."""
        answers = dict(I90_ANSWERS)
        answers.update(overrides or {})
        self.client.get(reverse("quiz:begin_app", args=["green-card"]))
        for _ in range(20):
            state = self.client.session[SESSION_KEY]
            if state.get("disqualified") or not state.get("current_id"):
                break
            question = Question.objects.get(id=state["current_id"])
            for keyword, value in answers.items():
                if keyword in question.text.lower():
                    option = question.options.get(value=value)
                    self.client.post(reverse("quiz:question"), {"option": option.id})
                    break
            else:
                self.fail(f"No test answer matches question: {question.text!r}")

    def finish_i90_quiz(self, overrides=None):
        self.take_i90_quiz(overrides)
        self.client.post(reverse("quiz:contact"), {
            "first_name": "Ana", "last_name": "Reyes",
            "email": "ana@example.com", "phone": "5125550100",
        })
        return Lead.objects.latest("created_at")

    def paid_case(self, package, email="ana@example.com"):
        user = User.objects.create_user(
            username=email, email=email, password="Str0ng!Pass",
            first_name="Ana", last_name="Reyes",
        )
        payment = Payment.objects.create(
            user=user, package=package, amount_cents=package.price_cents,
            stripe_checkout_session_id=f"cs_test_{user.pk}_{package.pk}",
        )
        _fulfill({
            "id": payment.stripe_checkout_session_id,
            "payment_status": "paid",
            "payment_intent": "pi_test",
        })
        self.client.force_login(user)
        return Case.objects.get(client=user)

    def i90_package(self, level):
        return Package.objects.get(application_type=self.i90, tier__level=level)


class SeedTests(TwoApplicationsBase):
    def test_i90_has_three_packages_and_no_enhanced(self):
        levels = list(Package.objects.filter(application_type=self.i90)
                      .values_list("tier__level", flat=True).order_by("tier__level"))
        self.assertEqual(levels, [Tier.Level.DIY, Tier.Level.REVIEW, Tier.Level.FULL_SERVICE])

    def test_citizenship_still_has_four_packages(self):
        self.assertEqual(Package.objects.filter(application_type=self.n400).count(), 4)

    def test_seed_is_repeatable(self):
        before = (WorkflowStepTemplate.objects.count(), DocumentCategory.objects.count(),
                  OfficialForm.objects.count(), Question.objects.count(), Package.objects.count())
        call_command("seed_i90")
        after = (WorkflowStepTemplate.objects.count(), DocumentCategory.objects.count(),
                 OfficialForm.objects.count(), Question.objects.count(), Package.objects.count())
        self.assertEqual(before, after)

    def test_reseeding_keeps_a_price_changed_in_admin(self):
        package = self.i90_package(Tier.Level.DIY)
        package.price_cents = 19900
        package.save()
        call_command("seed_i90")
        package.refresh_from_db()
        self.assertEqual(package.price_cents, 19900)

    def test_i90_counts(self):
        self.assertEqual(WorkflowStepTemplate.objects.filter(application_type=self.i90).count(), 7)
        self.assertEqual(DocumentCategory.objects.filter(application_type=self.i90).count(), 6)
        self.assertEqual(OfficialForm.objects.filter(application_type=self.i90).count(), 6)
        questionnaire = Questionnaire.objects.get(application_type=self.i90, is_active=True)
        self.assertEqual(questionnaire.questions.count(), 6)

    def test_every_i90_link_goes_to_uscis(self):
        for form in OfficialForm.objects.filter(application_type=self.i90):
            self.assertTrue(form.url.startswith("https://www.uscis.gov/"), form.code)


class PublicPagesTests(TwoApplicationsBase):
    def test_start_here_offers_both_applications(self):
        response = self.client.get(reverse("quiz:start"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Become a U.S. citizen")
        self.assertContains(response, "Renew or replace my green card")
        self.assertContains(response, reverse("quiz:intro", args=["citizenship"]))
        self.assertContains(response, reverse("quiz:intro", args=["green-card"]))

    def test_intro_page_for_each_application(self):
        for slug in ("citizenship", "green-card"):
            response = self.client.get(reverse("quiz:intro", args=[slug]))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, reverse("quiz:begin_app", args=[slug]))

    def test_unknown_application_is_a_404(self):
        self.assertEqual(self.client.get(reverse("quiz:intro", args=["nope"])).status_code, 404)
        self.assertEqual(self.client.get(reverse("application_detail", args=["nope"])).status_code, 404)

    def test_applications_list_page(self):
        response = self.client.get(reverse("applications"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "U.S. Citizenship")
        self.assertContains(response, "Green Card Renewal or Replacement")

    def test_green_card_page_shows_its_own_three_packages(self):
        response = self.client.get(reverse("application_detail", args=["green-card"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["packages"]), 3)
        self.assertContains(response, "$150")
        self.assertContains(response, "Track your case")
        self.assertNotContains(response, "interview")

    def test_citizenship_page_shows_four_packages(self):
        response = self.client.get(reverse("application_detail", args=["citizenship"]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.context["packages"]), 4)

    def test_home_page_links_to_applications(self):
        response = self.client.get(reverse("home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("applications"))
        self.assertContains(response, reverse("application_detail", args=["green-card"]))

    def test_inactive_application_is_hidden(self):
        ApplicationType.objects.filter(code="I-90").update(is_active=False)
        self.assertNotContains(self.client.get(reverse("quiz:start")),
                               "Renew or replace my green card")
        self.assertEqual(self.client.get(reverse("quiz:intro", args=["green-card"])).status_code, 404)


class I90QuizTests(TwoApplicationsBase):
    def test_simple_renewal_recommends_i90_diy(self):
        lead = self.finish_i90_quiz()
        self.assertTrue(lead.likely_eligible)
        self.assertEqual(lead.questionnaire.application_type, self.i90)
        self.assertEqual(lead.recommended_package, self.i90_package(Tier.Level.DIY))

    def test_progress_counts_six_questions(self):
        self.client.get(reverse("quiz:begin_app", args=["green-card"]))
        response = self.client.get(reverse("quiz:question"))
        self.assertContains(response, "Question 1 of 6")

    def test_two_year_card_stops_with_an_explanation(self):
        self.take_i90_quiz({"2-year card": "yes"})
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])
        response = self.client.get(reverse("quiz:result"))
        self.assertContains(response, "This isn&#x27;t the right application for you")
        self.assertContains(response, "2-year conditional green card")
        self.assertEqual(Lead.objects.count(), 0)       # no contact gate on a stop

    def test_one_flag_recommends_attorney_review(self):
        lead = self.finish_i90_quiz({"trip": "yes"})
        self.assertEqual(lead.recommended_package, self.i90_package(Tier.Level.REVIEW))

    def test_arrest_recommends_full_service_because_there_is_no_enhanced(self):
        # Strength-2 flag lands on "Enhanced", which I-90 does not sell, so the
        # recommendation moves up to the next package that exists.
        lead = self.finish_i90_quiz({"arrested": "yes"})
        self.assertEqual(lead.recommended_package, self.i90_package(Tier.Level.FULL_SERVICE))

    def test_preference_for_full_service_is_respected(self):
        lead = self.finish_i90_quiz({"how much help": "full"})
        self.assertEqual(lead.recommended_package, self.i90_package(Tier.Level.FULL_SERVICE))

    def test_result_page_mentions_citizenship_option(self):
        self.finish_i90_quiz()
        response = self.client.get(reverse("quiz:result"))
        self.assertContains(response, "apply for citizenship instead")

    def test_older_begin_link_still_starts_citizenship(self):
        self.client.get(reverse("quiz:begin"))
        self.assertEqual(self.client.session[SESSION_KEY]["app"], "N-400")

    def test_starting_another_application_resets_the_first(self):
        self.finish_i90_quiz()
        self.client.get(reverse("quiz:begin_app", args=["citizenship"]))
        self.assertEqual(self.client.session[SESSION_KEY]["app"], "N-400")
        # The I-90 result no longer unlocks checkout.
        response = self.client.get(reverse("checkout:packages"))
        self.assertEqual(response.status_code, 302)


class I90CheckoutTests(TwoApplicationsBase):
    def test_checkout_offers_only_i90_packages(self):
        self.finish_i90_quiz()
        response = self.client.get(reverse("checkout:packages"))
        self.assertEqual(response.status_code, 200)
        packages = response.context["packages"]
        self.assertEqual(len(packages), 3)
        self.assertTrue(all(p.application_type == self.i90 for p in packages))
        self.assertContains(response, "Recommended for you")

    def test_cannot_buy_a_citizenship_package_with_an_i90_result(self):
        self.finish_i90_quiz()
        citizenship = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        response = self.client.get(reverse("checkout:confirm", args=[citizenship.id]))
        self.assertEqual(response.status_code, 404)

    def test_can_confirm_an_i90_package(self):
        self.finish_i90_quiz()
        package = self.i90_package(Tier.Level.REVIEW)
        response = self.client.get(reverse("checkout:confirm", args=[package.id]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "$350")

    def test_diy_case_skips_the_attorney_meeting_step(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        self.assertEqual(case.application_type, self.i90)
        self.assertEqual(case.steps.count(), 6)
        self.assertFalse(case.steps.filter(template__requires_attorney_meeting=True).exists())

    def test_review_case_gets_all_seven_steps(self):
        case = self.paid_case(self.i90_package(Tier.Level.REVIEW))
        self.assertEqual(case.steps.count(), 7)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class I90PortalTests(TwoApplicationsBase):
    def add_doc(self, case, filename="file.pdf", **lookup):
        category = DocumentCategory.objects.get(application_type=case.application_type, **lookup)
        return Document.objects.create(
            case=case, category=category, file=ContentFile(b"%PDF-1.4 test", name=filename),
            original_filename=filename, size_bytes=13,
        )

    def test_every_portal_page_loads_for_an_i90_client(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        case.steps.update(status="available")     # the Application page needs its step open
        for name in ("dashboard", "application", "forms", "documents", "appointments", "help"):
            response = self.client.get(reverse(f"portal:{name}"))
            self.assertEqual(response.status_code, 200, name)

    def test_dashboard_talks_about_the_green_card(self):
        self.paid_case(self.i90_package(Tier.Level.DIY))
        response = self.client.get(reverse("portal:dashboard"))
        self.assertContains(response, "green card renewal")
        self.assertNotContains(response, "citizenship journey")

    def test_no_study_resources_for_i90(self):
        self.paid_case(self.i90_package(Tier.Level.DIY))
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertNotContains(dashboard, reverse("portal:resources"))
        self.assertEqual(self.client.get(reverse("portal:resources")).status_code, 302)

    def test_citizenship_client_still_has_study_resources(self):
        citizenship = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.ENHANCED)
        self.paid_case(citizenship)
        self.assertContains(self.client.get(reverse("portal:dashboard")), reverse("portal:resources"))
        self.assertEqual(self.client.get(reverse("portal:resources")).status_code, 200)

    def test_forms_page_shows_i90_forms_only(self):
        self.paid_case(self.i90_package(Tier.Level.DIY))
        response = self.client.get(reverse("portal:forms"))
        self.assertContains(response, "Get Form I-90 from USCIS")
        self.assertNotContains(response, "Get Form N-400 from USCIS")

    def test_every_step_page_renders(self):
        """Step text is stored as template source, so render each one."""
        case = self.paid_case(self.i90_package(Tier.Level.REVIEW))
        case.steps.update(status="available")
        for step in case.steps.select_related("template"):
            response = self.client.get(reverse("portal:step", args=[step.id]), follow=True)
            self.assertEqual(response.status_code, 200, step.template.title)

    def test_name_change_answer_pre_checks_the_name_change_documents(self):
        lead = self.finish_i90_quiz({"why do you need a new card": "name_change"})
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        lead.converted_user = case.client
        lead.save()
        self.client.get(reverse("portal:documents"))
        names = list(case.applicable_categories.values_list("name", flat=True))
        self.assertEqual(names, ["Legal name change documents"])

    def test_filing_guide_is_about_the_i90(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        profile = packet_guide._profile(case)
        self.assertEqual(profile["form"], "I-90")
        steps = packet_guide._fill(packet_guide.ONLINE_STEPS, profile)
        text = " ".join(title + " " + body for title, body in steps)
        self.assertIn("Form I-90", text)
        self.assertNotIn("N-400", text)
        self.assertNotIn("{", text)                     # every placeholder filled
        self.assertTrue(packet_guide.build_guide_pdf(case).startswith(b"%PDF"))

    def test_citizenship_guide_is_unchanged_in_substance(self):
        citizenship = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        case = self.paid_case(citizenship)
        steps = packet_guide._fill(packet_guide._mail_steps(fee_waiver=False),
                                   packet_guide._profile(case))
        text = " ".join(title + " " + body for title, body in steps)
        self.assertIn("N-400", text)
        self.assertIn("uscis.gov/n-400", text)
        self.assertNotIn("{", text)

    def test_i90_packet_page_and_zip(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        self.add_doc(case, "i90.pdf", form_code="I-90")
        self.add_doc(case, "card.pdf", order=1)
        services.self_certify(case)
        page = self.client.get(reverse("portal:packet"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Print and sign your I-90")
        self.assertEqual(self.client.get(reverse("portal:packet_zip")).status_code, 200)

    def test_fee_waiver_means_mail_for_i90(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        case.applicable_categories.add(
            DocumentCategory.objects.get(application_type=self.i90, form_code="I-912"))
        self.assertEqual(packet_guide.filing_mode(case), packet_guide.MODE_MAIL)
        self.assertTrue(packet_guide.build_guide_pdf(case).startswith(b"%PDF"))
