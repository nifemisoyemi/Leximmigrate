"""
catalog/tests.py — more than one application on the platform.

Covers the second application (I-90, renew or replace a green card) end to
end, and checks that it never leaks into the first (N-400, citizenship):
the "Start here" chooser, the public Applications pages, the I-90 eligibility
questions, package recommendation, checkout, case creation, the portal pages,
and the how-to-file PDF.

Also covers the flat-price immigration records request (FOIA), where our team
sends the request and delivers the records, and the quiz's "change my answer"
and "remember my earlier answer" behaviour.

Run:  python manage.py test catalog -v 2
"""

import tempfile
from unittest import mock

from django.core import mail
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from cases import services
from cases.models import Case, Document, Lead, Message, Payment
from catalog.models import (
    ApplicationType, DocumentCategory, OfficialForm, Package, Question,
    Questionnaire, ServiceOption, Tier, WorkflowStepTemplate,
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
        call_command("seed_foia")
        cls.n400 = ApplicationType.objects.get(code="N-400")
        cls.i90 = ApplicationType.objects.get(code="I-90")
        cls.foia = ApplicationType.objects.get(code="FOIA")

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
        self.assertContains(response, "$375")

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
        self.assertContains(response, "Download Form I-90")
        self.assertNotContains(response, "Download Form N-400")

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
        self.assertContains(page, "How to file")
        self.assertContains(page, reverse("portal:packet_guide"))
        self.assertEqual(self.client.get(reverse("portal:packet_zip")).status_code, 200)

    def test_fee_waiver_means_mail_for_i90(self):
        case = self.paid_case(self.i90_package(Tier.Level.DIY))
        case.applicable_categories.add(
            DocumentCategory.objects.get(application_type=self.i90, form_code="I-912"))
        self.assertEqual(packet_guide.filing_mode(case), packet_guide.MODE_MAIL)
        self.assertTrue(packet_guide.build_guide_pdf(case).startswith(b"%PDF"))


class QuizNavigationTests(TwoApplicationsBase):
    """Changing an answer, the browser's Back button, and remembered answers."""

    def start_i90(self):
        self.client.get(reverse("quiz:begin_app", args=["green-card"]))

    def current(self):
        return Question.objects.get(id=self.client.session[SESSION_KEY]["current_id"])

    def answer(self, value, question=None):
        """Answer `question` (default: the current one), the way the page's
        form does: it posts the question's own id along with the choice."""
        question = question or self.current()
        option = question.options.get(value=value)
        return self.client.post(reverse("quiz:question"),
                                {"option": option.id, "question_id": question.id})

    def test_wrong_answer_can_be_changed_from_the_stop_page(self):
        self.start_i90()
        first = self.current()
        self.answer("no")                                   # "No green card" -> stop
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])
        result = self.client.get(reverse("quiz:result"))
        self.assertContains(result, reverse("quiz:change_answer"))

        response = self.client.get(reverse("quiz:change_answer"))
        self.assertRedirects(response, reverse("quiz:question"))
        state = self.client.session[SESSION_KEY]
        self.assertFalse(state["disqualified"])
        self.assertEqual(state["current_id"], first.id)

        self.answer("yes")
        state = self.client.session[SESSION_KEY]
        self.assertFalse(state["disqualified"])
        self.assertNotEqual(state["current_id"], first.id)  # moved on to question 2

    def test_browser_back_after_a_stop_accepts_the_new_answer(self):
        """The bug report: answer No by mistake, press the browser's Back
        button, answer Yes. The new answer must be used."""
        self.start_i90()
        first = self.current()
        self.answer("no")
        response = self.answer("yes", question=first)       # re-submitting the old page
        self.assertRedirects(response, reverse("quiz:question"))
        state = self.client.session[SESSION_KEY]
        self.assertFalse(state["disqualified"])
        self.assertEqual(state["answers"][str(first.id)], "yes")

    def test_browser_back_that_reloads_the_page_reopens_the_question(self):
        """Most browsers reload the question page on Back instead of showing
        the old copy. That reload must reopen the question, not bounce the
        visitor back to "not eligible"."""
        self.start_i90()
        first = self.current()
        self.answer("no")
        response = self.client.get(reverse("quiz:question"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["question"], first)
        self.assertEqual(response.context["selected"], "no")    # shows what they picked
        self.answer("yes")
        self.assertFalse(self.client.session[SESSION_KEY]["disqualified"])

    def test_back_from_the_contact_page_reopens_the_last_question(self):
        self.take_i90_quiz()                                    # all six answered
        state = self.client.session[SESSION_KEY]
        self.assertIsNone(state["current_id"])
        last = state["history"][-1]
        response = self.client.get(reverse("quiz:question"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["question"].id, last)
        self.assertEqual(response.context["selected"], "diy")

    def test_same_fix_works_for_citizenship(self):
        self.client.get(reverse("quiz:begin_app", args=["citizenship"]))
        first = self.current()
        self.answer("no")                                   # under 18 -> stop
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])
        self.answer("yes", question=first)
        self.assertFalse(self.client.session[SESSION_KEY]["disqualified"])

    def test_browser_back_to_an_earlier_question_rewinds_the_quiz(self):
        self.start_i90()
        first = self.current()
        self.answer("yes")
        second = self.current()
        self.answer("no")
        self.answer("expiring")
        self.answer("yes", question=first)                  # two pages back, answered again
        state = self.client.session[SESSION_KEY]
        self.assertEqual(state["current_id"], second.id)
        self.assertEqual(state["history"], [first.id])
        self.assertEqual(set(state["answers"]), {str(first.id)})

    def test_rewinding_removes_a_flag_that_no_longer_applies(self):
        self.start_i90()
        self.answer("yes"); self.answer("no"); self.answer("expiring")
        trip = self.current()
        self.answer("yes")                                  # long trip -> 1 flag
        self.assertEqual(self.client.session[SESSION_KEY]["flag_score"], 1)
        self.answer("no", question=trip)                    # changed their mind
        self.assertEqual(self.client.session[SESSION_KEY]["flag_score"], 0)

    def test_back_button_shows_the_earlier_answer_selected(self):
        self.start_i90()
        self.answer("yes")
        second = self.current()
        self.answer("no")
        self.client.get(reverse("quiz:back"))
        response = self.client.get(reverse("quiz:question"))
        self.assertEqual(response.context["question"], second)
        self.assertEqual(response.context["selected"], "no")
        self.assertContains(response, "checked")

    def test_fresh_question_has_nothing_selected(self):
        self.start_i90()
        response = self.client.get(reverse("quiz:question"))
        self.assertIsNone(response.context["selected"])
        self.assertNotContains(response, " checked")

    def test_remembered_answer_does_not_count_until_chosen_again(self):
        self.start_i90()
        self.answer("yes"); self.answer("no"); self.answer("expiring")
        self.answer("yes")                                  # long trip -> flag
        self.client.get(reverse("quiz:back"))               # back to the trip question
        state = self.client.session[SESSION_KEY]
        self.assertEqual(state["flag_score"], 0)            # shown as selected, not counted
        self.assertEqual(state["remembered"][str(state["current_id"])], "yes")

    def test_starting_over_forgets_remembered_answers(self):
        self.start_i90()
        self.answer("yes")
        self.start_i90()
        self.assertEqual(self.client.session[SESSION_KEY]["remembered"], {})


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class RecordsRequestTests(TwoApplicationsBase):
    """The flat-price immigration records request (FOIA)."""

    def package(self):
        return Package.objects.get(application_type=self.foia)

    def take_quiz(self, whose="mine", hearing="no", a_number="yes"):
        self.client.get(reverse("quiz:begin_app", args=["immigration-records"]))
        for value in (whose, hearing, a_number):
            state = self.client.session[SESSION_KEY]
            if state.get("disqualified") or not state.get("current_id"):
                break
            question = Question.objects.get(id=state["current_id"])
            self.client.post(reverse("quiz:question"),
                             {"option": question.options.get(value=value).id,
                              "question_id": question.id})

    def finish_quiz(self, **answers):
        self.take_quiz(**answers)
        self.client.post(reverse("quiz:contact"), {
            "first_name": "Luis", "last_name": "Mora",
            "email": "luis@example.com", "phone": "5125550100",
        })
        return Lead.objects.latest("created_at")

    def add_doc(self, case, filename="file.pdf", **lookup):
        category = DocumentCategory.objects.get(application_type=self.foia, **lookup)
        return Document.objects.create(
            case=case, category=category, file=ContentFile(b"%PDF-1.4 test", name=filename),
            original_filename=filename, size_bytes=13,
        )

    def step(self, case, order):
        return case.steps.select_related("template").get(template__order=order)

    def case_ready_for_staff(self):
        """A paid case where the client has done their part: read the intro,
        uploaded the signed form and an ID, and sent it to our team."""
        case = self.paid_case(self.package(), email="luis@example.com")
        self.client.post(reverse("portal:step", args=[self.step(case, 1).id]), {"action": "complete"})
        self.add_doc(case, "g639.pdf", form_code="G-639")
        self.client.post(reverse("portal:application"), {"action": "complete"})
        self.add_doc(case, "passport.jpg", order=1)
        self.client.post(reverse("portal:documents"), {"action": "submit"})
        case.refresh_from_db()
        return case

    # -- catalog -------------------------------------------------------------

    def test_one_flat_fee_package(self):
        packages = Package.objects.filter(application_type=self.foia)
        self.assertEqual(packages.count(), 1)
        self.assertEqual(packages.first().tier.level, Tier.Level.FLAT)
        # 5 steps for everyone, plus 1 that only FBI choosers get.
        self.assertEqual(WorkflowStepTemplate.objects.filter(application_type=self.foia).count(), 6)

    def test_seed_is_repeatable_and_keeps_an_admin_price(self):
        package = self.package()
        package.price_cents = 24900
        package.save()
        before = (WorkflowStepTemplate.objects.count(), DocumentCategory.objects.count(),
                  Question.objects.count(), Package.objects.count(), Tier.objects.count())
        call_command("seed_foia")
        after = (WorkflowStepTemplate.objects.count(), DocumentCategory.objects.count(),
                 Question.objects.count(), Package.objects.count(), Tier.objects.count())
        self.assertEqual(before, after)
        package.refresh_from_db()
        self.assertEqual(package.price_cents, 24900)

    def test_flat_fee_does_not_appear_on_other_applications(self):
        for app in (self.n400, self.i90):
            self.assertFalse(Package.objects.filter(
                application_type=app, tier__level=Tier.Level.FLAT).exists())

    # -- public pages and quiz -------------------------------------------------

    def test_start_here_offers_three_choices(self):
        response = self.client.get(reverse("quiz:start"))
        self.assertContains(response, "Get a copy of my immigration records")
        self.assertEqual(len(response.context["applications"]), 3)

    def test_public_page_shows_one_flat_price(self):
        response = self.client.get(reverse("application_detail", args=["immigration-records"]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "One flat price.")
        self.assertContains(response, "$250")
        self.assertContains(response, "+$100")                  # the FBI add-on
        self.assertEqual(len(response.context["packages"]), 1)

    def test_quiz_leads_to_the_flat_package(self):
        lead = self.finish_quiz()
        self.assertTrue(lead.likely_eligible)
        self.assertEqual(lead.recommended_package, self.package())
        self.assertContains(self.client.get(reverse("quiz:result")), "We can help with that")

    def test_quiz_has_three_questions(self):
        self.client.get(reverse("quiz:begin_app", args=["immigration-records"]))
        self.assertContains(self.client.get(reverse("quiz:question")), "Question 1 of 3")

    def test_person_who_cannot_sign_is_stopped(self):
        self.take_quiz(whose="cannot_sign")
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])
        self.assertContains(self.client.get(reverse("quiz:result")),
                            "This one needs a closer look")

    def test_checkout_shows_one_package_without_a_recommended_badge(self):
        self.finish_quiz()
        response = self.client.get(reverse("checkout:packages"))
        self.assertEqual(len(response.context["packages"]), 1)
        self.assertContains(response, "One flat price.")
        self.assertNotContains(response, "Recommended for you")
        self.assertEqual(self.client.get(
            reverse("checkout:confirm", args=[self.package().id])).status_code, 200)

    # -- the client's portal ---------------------------------------------------

    def test_new_case_has_five_steps_and_loads_every_page(self):
        case = self.paid_case(self.package())
        self.assertEqual(case.steps.count(), 5)
        case.steps.update(status="available")
        for name in ("dashboard", "application", "forms", "documents", "appointments", "help"):
            self.assertEqual(self.client.get(reverse(f"portal:{name}")).status_code, 200, name)
        for step in case.steps.all():
            response = self.client.get(reverse("portal:step", args=[step.id]), follow=True)
            self.assertEqual(response.status_code, 200)

    def test_signed_form_is_required_before_moving_on(self):
        case = self.paid_case(self.package())
        self.client.post(reverse("portal:step", args=[self.step(case, 1).id]), {"action": "complete"})
        self.client.post(reverse("portal:application"), {"action": "complete"})
        self.assertNotEqual(self.step(case, 2).status, "complete")      # nothing uploaded yet
        self.add_doc(case, "g639.pdf", form_code="G-639")
        self.client.post(reverse("portal:application"), {"action": "complete"})
        self.assertEqual(self.step(case, 2).status, "complete")

    def test_sending_to_our_team_waits_for_staff(self):
        case = self.case_ready_for_staff()
        self.assertEqual(case.status, Case.Status.PENDING_REVIEW)
        self.assertEqual(self.step(case, 4).status, "locked")
        self.assertIsNone(services.complete_firm_step(case))             # nothing to do yet

    def test_client_cannot_tick_off_the_step_our_team_performs(self):
        case = self.case_ready_for_staff()
        services.pass_review(case)
        send_step = self.step(case, 4)
        self.assertEqual(send_step.status, "available")
        page = self.client.get(reverse("portal:step", args=[send_step.id]))
        self.assertContains(page, "Our team does this step for you")
        self.assertFalse(page.context["can_self_complete"])
        self.client.post(reverse("portal:step", args=[send_step.id]), {"action": "complete"})
        self.assertEqual(self.step(case, 4).status, "available")         # still ours to do

    def test_staff_completing_our_step_opens_the_last_step_and_emails_the_client(self):
        case = self.case_ready_for_staff()
        services.pass_review(case)
        mail.outbox.clear()
        done = services.complete_firm_step(case)
        self.assertEqual(done.template.title, "We send your request")
        self.assertEqual(self.step(case, 4).status, "complete")
        self.assertEqual(self.step(case, 6).status, "available")     # "Receive your records"
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("We send your request", mail.outbox[0].subject)

    def test_no_filing_packet_for_a_records_request(self):
        case = self.case_ready_for_staff()
        mail.outbox.clear()
        services.pass_review(case)
        self.assertFalse(services.packet_ready(case))
        self.assertFalse(any("filing packet" in m.subject.lower() for m in mail.outbox))
        self.assertEqual(self.client.get(reverse("portal:packet")).status_code, 302)
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), reverse("portal:packet"))

    def test_records_from_our_team_show_on_the_documents_page(self):
        case = self.case_ready_for_staff()
        before = self.client.get(reverse("portal:documents")).context["applicable_count"]
        self.add_doc(case, "your-immigration-file.pdf", order=20)
        page = self.client.get(reverse("portal:documents"))
        self.assertContains(page, "From our team")
        self.assertContains(page, "your-immigration-file.pdf")
        self.assertEqual(page.context["applicable_count"], before)       # not part of the checklist

    def test_staff_can_add_the_records_in_admin_and_the_client_is_emailed(self):
        case = self.case_ready_for_staff()
        staff = User.objects.create_superuser(
            username="staff@example.com", email="staff@example.com", password="Str0ng!Pass")
        self.client.force_login(staff)
        records = DocumentCategory.objects.get(application_type=self.foia, is_firm_provided=True)
        add_page = self.client.get(reverse("admin:cases_document_add"))
        self.assertContains(add_page, "Your immigration records")
        self.assertNotContains(add_page, "A government-issued photo ID")  # firm categories only
        mail.outbox.clear()
        response = self.client.post(reverse("admin:cases_document_add"), {
            "case": case.id, "category": records.id,
            "file": SimpleUploadedFile("records.pdf", b"%PDF-1.4 records", content_type="application/pdf"),
        })
        self.assertEqual(response.status_code, 302)
        document = Document.objects.get(case=case, category=records)
        self.assertEqual(document.status, Document.Status.APPROVED)
        self.assertTrue(document.original_filename.startswith("records"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["luis@example.com"])

    def test_client_cannot_upload_into_the_records_section(self):
        case = self.paid_case(self.package())
        case.steps.update(status="available")
        records = DocumentCategory.objects.get(application_type=self.foia, is_firm_provided=True)
        self.client.post(reverse("portal:documents"), {
            "action": "upload", "category_id": records.id,
            "file": SimpleUploadedFile("fake.pdf", b"%PDF-1.4", content_type="application/pdf"),
        })
        self.assertFalse(Document.objects.filter(case=case, category=records).exists())

    def test_court_hearing_answer_pre_checks_the_hearing_notice(self):
        lead = self.finish_quiz(hearing="yes")
        case = self.paid_case(self.package(), email="luis@example.com")
        lead.converted_user = case.client
        lead.save()
        self.client.get(reverse("portal:documents"))
        self.assertEqual(list(case.applicable_categories.values_list("name", flat=True)),
                         ["Immigration court hearing notice"])

    # -- nothing changed for the other applications ---------------------------

    def test_citizenship_full_service_client_can_still_complete_firm_steps(self):
        full = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.FULL_SERVICE)
        case = self.paid_case(full, email="full@example.com")
        case.steps.update(status="available")
        firm_step = case.steps.filter(
            template__firm_performed_for_full_service=True,
            template__is_application_step=False).first()
        page = self.client.get(reverse("portal:step", args=[firm_step.id]))
        self.assertTrue(page.context["can_self_complete"])
        self.assertNotContains(page, "Our team does this step for you")


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class WalkthroughChangesTests(TwoApplicationsBase):
    """Changes from the site walkthrough: a home page about every service,
    one-click form downloads, My Forms / My Documents, and a simpler filing page."""

    def n400_package(self, level):
        return Package.objects.get(application_type=self.n400, tier__level=level)

    def add_doc(self, case, filename="file.pdf", **lookup):
        category = DocumentCategory.objects.get(application_type=case.application_type, **lookup)
        return Document.objects.create(
            case=case, category=category, file=ContentFile(b"%PDF-1.4 test", name=filename),
            original_filename=filename, size_bytes=13,
        )

    # -- public site -----------------------------------------------------------

    def test_home_page_is_about_all_three_services(self):
        response = self.client.get(reverse("home"))
        for slug in ("citizenship", "green-card", "immigration-records"):
            self.assertContains(response, reverse("application_detail", args=[slug]))
            self.assertContains(response, reverse("quiz:intro", args=[slug]))
        self.assertNotContains(response, "Choose your level of support")
        self.assertNotContains(response, "Rockstar")            # the old package cards
        self.assertNotContains(response, "$620")                # no prices on the home page

    def test_packages_tab_is_gone_from_the_menus(self):
        response = self.client.get(reverse("home"))
        self.assertNotContains(response, ">Packages</a>")
        self.assertContains(response, ">Applications</a>")

    def test_green_card_prices(self):
        prices = {p.tier.level: p.price_cents
                  for p in Package.objects.filter(application_type=self.i90)}
        self.assertEqual(prices, {Tier.Level.DIY: 15000, Tier.Level.REVIEW: 37500,
                                  Tier.Level.FULL_SERVICE: 97000})

    def test_set_prices_flag_overwrites_an_old_price(self):
        package = self.i90_package(Tier.Level.REVIEW)
        package.price_cents = 35000
        package.save()
        call_command("seed_i90", "--set-prices")
        package.refresh_from_db()
        self.assertEqual(package.price_cents, 37500)

    # -- portal menu -----------------------------------------------------------

    def test_portal_logo_goes_to_the_home_page(self):
        self.paid_case(self.n400_package(Tier.Level.DIY))
        response = self.client.get(reverse("portal:dashboard"))
        self.assertContains(response, '<a class="logo" href="/"')

    def test_side_menu_has_my_forms_and_my_documents_not_the_steps(self):
        self.paid_case(self.n400_package(Tier.Level.DIY))
        response = self.client.get(reverse("portal:dashboard"))
        self.assertContains(response, 'title="My Forms"')
        self.assertContains(response, 'title="My Documents"')
        self.assertContains(response, 'title="Download Forms"')
        self.assertNotContains(response, 'title="Application"')
        self.assertNotContains(response, 'title="Documents"')

    def test_my_forms_and_my_documents_list_only_their_own_files(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        self.add_doc(case, "my-n400.pdf", form_code="N-400")
        self.add_doc(case, "green-card.jpg", order=1)
        forms_page = self.client.get(reverse("portal:my_forms"))
        self.assertContains(forms_page, "my-n400.pdf")
        self.assertNotContains(forms_page, "green-card.jpg")
        docs_page = self.client.get(reverse("portal:my_documents"))
        self.assertContains(docs_page, "green-card.jpg")
        self.assertNotContains(docs_page, "my-n400.pdf")

    def test_my_pages_work_before_anything_is_uploaded(self):
        self.paid_case(self.n400_package(Tier.Level.DIY))
        self.assertContains(self.client.get(reverse("portal:my_forms")),
                            "You have not uploaded any forms yet")
        self.assertContains(self.client.get(reverse("portal:my_documents")),
                            "You have not uploaded any documents yet")

    def test_my_documents_shows_files_from_our_team(self):
        case = self.paid_case(Package.objects.get(application_type=self.foia))
        self.add_doc(case, "your-file.pdf", order=20)
        self.assertContains(self.client.get(reverse("portal:my_documents")), "your-file.pdf")

    # -- application step ------------------------------------------------------

    def test_application_step_has_a_one_click_download_for_the_form(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        case.steps.update(status="available")
        response = self.client.get(reverse("portal:application"))
        self.assertContains(response, "Download Form N-400")
        self.assertContains(
            response, "https://www.uscis.gov/sites/default/files/document/forms/n-400.pdf")
        self.assertContains(response, "1. Download the blank form")
        self.assertContains(response, "2. Upload your completed form here")

    def test_extra_form_is_switched_on_and_off_from_its_own_card(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        case.steps.update(status="available")
        waiver = DocumentCategory.objects.get(application_type=self.n400, form_code="I-912")
        page = self.client.get(reverse("portal:application"))
        self.assertNotContains(page, "Download Form I-912")     # not needed yet
        self.client.post(reverse("portal:application"),
                         {"action": "toggle_one", "category_id": waiver.id})
        self.assertIn(waiver, case.applicable_categories.all())
        self.assertContains(self.client.get(reverse("portal:application")), "Download Form I-912")
        self.client.post(reverse("portal:application"),
                         {"action": "toggle_one", "category_id": waiver.id})
        self.assertNotIn(waiver, case.applicable_categories.all())

    def test_main_form_cannot_be_switched_off(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        case.steps.update(status="available")
        main = DocumentCategory.objects.get(application_type=self.n400, form_code="N-400")
        self.client.post(reverse("portal:application"),
                         {"action": "toggle_one", "category_id": main.id})
        self.assertNotIn(main, case.applicable_categories.all())
        self.assertContains(self.client.get(reverse("portal:application")), "Download Form N-400")

    # -- documents step --------------------------------------------------------

    def test_documents_page_tells_clients_to_review_and_select(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        case.steps.update(status="available")
        response = self.client.get(reverse("portal:documents"))
        self.assertContains(response, "Please review this list carefully")
        self.assertContains(response, "Does this apply to you?")

    def test_apply_to_you_section_is_hidden_after_submitting(self):
        case = self.paid_case(self.n400_package(Tier.Level.REVIEW))
        case.steps.update(status="available")
        self.add_doc(case, "n400.pdf", form_code="N-400")
        for category in DocumentCategory.objects.filter(
                application_type=self.n400, is_required=True, is_form=False):
            self.add_doc(case, "doc.pdf", order=category.order)
        self.client.post(reverse("portal:documents"), {"action": "submit"})
        case.refresh_from_db()
        self.assertEqual(case.status, Case.Status.PENDING_REVIEW)
        response = self.client.get(reverse("portal:documents"))
        self.assertNotContains(response, "Does this apply to you?")
        self.assertNotContains(response, "Please review this list carefully")

    # -- filing ----------------------------------------------------------------

    def test_filing_page_has_a_how_to_file_button_and_no_instruction_box(self):
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        self.add_doc(case, "n400.pdf", form_code="N-400")
        self.add_doc(case, "card.pdf", order=1)
        services.self_certify(case)
        response = self.client.get(reverse("portal:packet"))
        self.assertContains(response, ">How to file</a>")
        self.assertNotContains(response, "Recommended: file online")
        self.assertNotContains(response, "Read the filing instructions")

    def test_guide_explains_how_to_create_a_uscis_account(self):
        titles = [title for title, _ in packet_guide.ONLINE_STEPS]
        self.assertIn("Create your USCIS account", titles)
        self.assertNotIn("Sign in to your USCIS account", titles)
        case = self.paid_case(self.n400_package(Tier.Level.DIY))
        self.assertTrue(packet_guide.build_guide_pdf(case).startswith(b"%PDF"))

    def test_file_step_says_you_are_ready_to_file(self):
        for package in (self.n400_package(Tier.Level.DIY), self.i90_package(Tier.Level.DIY)):
            self.client.logout()
            case = self.paid_case(package, email=f"ready{package.pk}@example.com")
            case.steps.update(status="available")
            case.status = Case.Status.ACTIVE
            case.save()
            file_step = case.steps.get(template__requires_review_to_unlock=True)
            response = self.client.get(reverse("portal:step", args=[file_step.id]))
            self.assertContains(response, "ready to file")


class RecordsAgencyChoiceTests(TwoApplicationsBase):
    """Choosing agencies for a records request. USCIS, CBP and ICE are $250
    each (all three: $750). The FBI background check is a $100 add-on, and
    clients who choose it get one extra step."""

    def setUp(self):
        self.package = Package.objects.get(application_type=self.foia)
        self.agency = {o.code: o for o in ServiceOption.objects.filter(application_type=self.foia)}

    def reach_confirm(self):
        """Take the records quiz and leave contact details, so checkout opens."""
        self.client.get(reverse("quiz:begin_app", args=["immigration-records"]))
        for value in ("mine", "no", "yes"):
            question = Question.objects.get(id=self.client.session[SESSION_KEY]["current_id"])
            self.client.post(reverse("quiz:question"),
                             {"option": question.options.get(value=value).id,
                              "question_id": question.id})
        self.client.post(reverse("quiz:contact"), {
            "first_name": "Luis", "last_name": "Mora",
            "email": "luis@example.com", "phone": "5125550100",
        })
        return reverse("checkout:confirm", args=[self.package.id])

    def confirm(self, *codes):
        return self.client.post(self.reach_confirm(), {
            "options": [self.agency[c].id for c in codes],
            "acknowledge": "on", "agree_terms": "on",
        })

    def log_in(self):
        user = User.objects.create_user(
            username="luis@example.com", email="luis@example.com", password="Str0ng!Pass",
            first_name="Luis", last_name="Mora")
        self.client.force_login(user)
        return user

    def pay(self):
        """Press "Pay" with Stripe replaced by a stand-in, then deliver the
        "payment succeeded" message the way Stripe would."""
        fake = mock.Mock(id="cs_test_agencies", url="https://stripe.example/pay")
        with mock.patch("checkout.views.stripe.checkout.Session.create", return_value=fake) as create:
            self.client.post(reverse("checkout:pay"))
        _fulfill({"id": "cs_test_agencies", "payment_status": "paid", "payment_intent": "pi_test"})
        return create

    # -- prices --------------------------------------------------------------

    def total(self, *codes):
        return self.package.total_for(self.agency[c] for c in codes)

    def test_price_rule(self):
        self.assertEqual(self.total("USCIS"), 25000)
        self.assertEqual(self.total("CBP"), 25000)
        self.assertEqual(self.total("USCIS", "ICE"), 50000)
        self.assertEqual(self.total("USCIS", "CBP", "ICE"), 70000)          # bundle: $700, not $750
        self.assertEqual(self.total("USCIS", "CBP", "ICE", "FBI"), 80000)   # bundle + $100 add-on
        self.assertEqual(self.total("USCIS", "FBI"), 35000)

    def test_no_bundle_price_means_prices_simply_add_up(self):
        self.package.all_options_price_cents = None
        self.package.save()
        self.assertEqual(self.total("USCIS", "CBP", "ICE"), 75000)

    def test_bundle_needs_every_active_main_agency(self):
        # Turn ICE off: USCIS + CBP is now "all of them", so the bundle applies.
        ServiceOption.objects.filter(pk=self.agency["ICE"].pk).update(is_active=False)
        self.assertEqual(self.total("USCIS", "CBP"), 70000)
        self.assertEqual(self.total("USCIS"), 25000)

    def test_packages_without_choices_keep_their_plain_price(self):
        citizenship = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        self.assertEqual(citizenship.total_for([]), citizenship.price_cents)

    def test_admin_price_survives_a_reseed_unless_forced(self):
        fbi = self.agency["FBI"]
        fbi.price_cents = 5000
        fbi.save()
        call_command("seed_foia")
        fbi.refresh_from_db()
        self.assertEqual(fbi.price_cents, 5000)
        call_command("seed_foia", "--set-prices")
        fbi.refresh_from_db()
        self.assertEqual(fbi.price_cents, 10000)

    # -- the confirm page ----------------------------------------------------

    def test_confirm_page_lists_four_agencies_with_uscis_checked(self):
        response = self.client.get(self.reach_confirm())
        self.assertEqual(response.status_code, 200)
        self.assertEqual([o.code for o in response.context["options"]], ["USCIS", "CBP", "ICE", "FBI"])
        self.assertEqual(response.context["chosen_ids"], {self.agency["USCIS"].id})
        self.assertContains(response, "Which records do you want?")
        self.assertContains(response, "Choose all 3 main agencies together for $700")
        self.assertEqual(response.context["total_display"], "$250")

    def test_at_least_one_agency_is_required(self):
        response = self.confirm()
        self.assertEqual(response.status_code, 200)             # stays on the page
        self.assertContains(response, "Please choose at least one.")
        self.assertNotIn("checkout", self.client.session)

    def test_choices_survive_a_forgotten_checkbox(self):
        response = self.client.post(self.reach_confirm(), {
            "options": [self.agency["CBP"].id, self.agency["ICE"].id], "acknowledge": "on",
        })
        self.assertContains(response, "Please check both boxes")
        self.assertEqual(response.context["chosen_ids"],
                         {self.agency["CBP"].id, self.agency["ICE"].id})
        self.assertEqual(response.context["total_display"], "$500")

    def test_an_agency_from_nowhere_is_ignored(self):
        self.confirm("USCIS")
        state = self.client.session["checkout"]
        self.assertEqual(state["option_ids"], [self.agency["USCIS"].id])
        self.client.post(reverse("checkout:confirm", args=[self.package.id]), {
            "options": [self.agency["USCIS"].id, 999999], "acknowledge": "on", "agree_terms": "on",
        })
        self.assertEqual(self.client.session["checkout"]["option_ids"], [self.agency["USCIS"].id])

    def test_citizenship_confirm_page_has_no_agency_question(self):
        self.finish_i90_quiz()                                   # any lead; then look at an I-90 package
        package = self.i90_package(Tier.Level.DIY)
        response = self.client.get(reverse("checkout:confirm", args=[package.id]))
        self.assertNotContains(response, "Which records do you want?")
        self.assertEqual(response.context["total_display"], "$150")

    # -- paying --------------------------------------------------------------

    def test_fbi_cannot_be_bought_by_itself(self):
        response = self.confirm("FBI")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "can&#x27;t be bought by itself")
        self.assertNotIn("checkout", self.client.session)

    def test_three_agencies_cost_700_and_stripe_is_charged_that(self):
        self.log_in()
        self.confirm("USCIS", "CBP", "ICE")
        page = self.client.get(reverse("checkout:pay"))
        self.assertContains(page, "$700")
        self.assertContains(page, "Records from: USCIS, CBP, ICE")
        create = self.pay()
        line_item = create.call_args.kwargs["line_items"][0]["price_data"]
        self.assertEqual(line_item["unit_amount"], 70000)
        self.assertIn("USCIS, CBP, ICE", line_item["product_data"]["name"])
        payment = Payment.objects.get(stripe_checkout_session_id="cs_test_agencies")
        self.assertEqual(payment.amount_cents, 70000)

    def test_case_remembers_the_agencies_and_shows_them(self):
        user = self.log_in()
        self.confirm("USCIS", "CBP")
        self.pay()
        case = Case.objects.get(client=user)
        self.assertEqual(sorted(o.code for o in case.options.all()), ["CBP", "USCIS"])
        self.assertContains(self.client.get(reverse("portal:dashboard")), "(USCIS, CBP)")

    def test_fbi_step_only_for_clients_who_chose_the_fbi(self):
        user = self.log_in()
        self.confirm("USCIS", "FBI")
        self.pay()
        case = Case.objects.get(client=user)
        titles = list(case.steps.order_by("template__order").values_list("template__title", flat=True))
        self.assertEqual(len(titles), 6)
        self.assertIn("Request your FBI record", titles)
        self.assertLess(titles.index("We send your request"), titles.index("Request your FBI record"))

    def test_no_fbi_step_without_the_fbi(self):
        user = self.log_in()
        self.confirm("USCIS")
        self.pay()
        case = Case.objects.get(client=user)
        self.assertEqual(case.steps.count(), 5)
        self.assertFalse(case.steps.filter(template__title="Request your FBI record").exists())

    def test_fbi_step_page_renders_and_the_client_completes_it(self):
        user = self.log_in()
        self.confirm("USCIS", "FBI")
        self.pay()
        case = Case.objects.get(client=user)
        case.steps.update(status="available")
        fbi_step = case.steps.get(template__title="Request your FBI record")
        page = self.client.get(reverse("portal:step", args=[fbi_step.id]))
        self.assertContains(page, "fingerprints")
        self.assertTrue(page.context["can_self_complete"])       # theirs to do, not the firm's

    def test_cannot_pay_for_a_records_request_with_no_agency(self):
        self.log_in()
        self.reach_confirm()
        session = self.client.session
        session["checkout"] = {"package_id": self.package.id, "acknowledged": True, "option_ids": []}
        session.save()
        response = self.client.get(reverse("checkout:pay"))
        self.assertRedirects(response, reverse("checkout:confirm", args=[self.package.id]))

    def test_receipt_shows_what_was_actually_charged(self):
        self.log_in()
        self.confirm("USCIS", "CBP", "ICE", "FBI")
        mail.outbox.clear()
        self.pay()
        receipt = next(m for m in mail.outbox if "receipt" in m.subject.lower())
        self.assertIn("$800", receipt.body)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class MessagesAndNavigationTests(TwoApplicationsBase):
    """December notes: Messages, the welcome introduction, step navigation,
    and the smaller fixes (no case number, File step link, header buttons)."""

    def review_case(self):
        package = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.REVIEW)
        case = self.paid_case(package)
        case.steps.update(status="available")
        return case

    def add_doc(self, case, filename="file.pdf", **lookup):
        category = DocumentCategory.objects.get(application_type=case.application_type, **lookup)
        return Document.objects.create(
            case=case, category=category, file=ContentFile(b"%PDF-1.4 test", name=filename),
            original_filename=filename, size_bytes=13,
        )

    def submit_documents(self, case):
        self.add_doc(case, "n400.pdf", form_code="N-400")
        for category in DocumentCategory.objects.filter(
                application_type=self.n400, is_required=True, is_form=False):
            self.add_doc(case, "doc.pdf", order=category.order)
        self.client.post(reverse("portal:documents"), {"action": "submit"})
        case.refresh_from_db()

    # -- messages ------------------------------------------------------------

    def test_a_new_case_starts_with_a_welcome_message(self):
        case = self.review_case()
        self.assertEqual(case.messages.count(), 1)
        self.assertEqual(case.messages.first().kind, Message.Kind.UPDATE)

    def test_approval_posts_a_message_and_shows_on_the_dashboard(self):
        case = self.review_case()
        self.submit_documents(case)
        self.client.get(reverse("portal:messages"))             # read everything so far
        services.pass_review(case)
        subjects = list(case.messages.filter(read_at__isnull=True).values_list("subject", flat=True))
        self.assertIn("Your documents are approved", subjects)
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertContains(dashboard, "Your documents are approved")
        self.assertContains(dashboard, "side-count")             # unread badge in the menu

    def test_reading_messages_clears_the_dashboard_banner(self):
        case = self.review_case()
        self.submit_documents(case)
        services.pass_review(case)
        inbox = self.client.get(reverse("portal:messages"))
        self.assertContains(inbox, "Your documents are approved")
        self.assertFalse(case.messages.filter(read_at__isnull=True).exists())
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertNotContains(dashboard, "msg-banner")
        self.assertNotContains(dashboard, "side-count")

    def test_needs_revision_message_says_what_to_fix_and_links_there(self):
        from cases.notifications import send_needs_revision
        case = self.review_case()
        document = self.add_doc(case, "blurry-card.jpg", order=1)
        document.status = Document.Status.NEEDS_REVISION
        document.review_note = "The photo is too dark to read."
        document.save()
        send_needs_revision(document)
        message = case.messages.first()
        self.assertEqual(message.subject, "A document needs your attention")
        self.assertIn("blurry-card.jpg", message.body)
        self.assertIn("too dark to read", message.body)
        self.assertEqual(message.action_url, reverse("portal:documents"))

    def test_staff_can_write_a_message_and_the_client_is_emailed(self):
        case = self.review_case()
        staff = User.objects.create_superuser(
            username="staff@example.com", email="staff@example.com", password="Str0ng!Pass")
        self.client.force_login(staff)
        mail.outbox.clear()
        response = self.client.post(reverse("admin:cases_message_add"), {
            "case": case.id, "subject": "Please call the office",
            "body": "We have a quick question about your travel dates.",
        })
        self.assertEqual(response.status_code, 302)
        message = Message.objects.get(subject="Please call the office")
        self.assertEqual(message.kind, Message.Kind.ATTORNEY)
        self.assertEqual(message.sender, staff)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [case.client.email])
        self.assertNotIn("travel dates", mail.outbox[0].body)    # the email only says "you have a message"

    def test_a_client_cannot_see_another_clients_messages(self):
        mine = self.review_case()
        other_user = User.objects.create_user(
            username="other@example.com", email="other@example.com", password="Str0ng!Pass")
        payment = Payment.objects.create(
            user=other_user, package=mine.package, amount_cents=1,
            stripe_checkout_session_id="cs_test_other")
        _fulfill({"id": "cs_test_other", "payment_status": "paid", "payment_intent": "pi"})
        other_case = Case.objects.get(client=other_user)
        Message.objects.create(case=other_case, subject="Private to someone else", body="x")
        self.assertNotContains(self.client.get(reverse("portal:messages")), "Private to someone else")

    # -- welcome introduction ------------------------------------------------

    def test_welcome_shows_until_it_is_closed(self):
        case = self.review_case()
        first = self.client.get(reverse("portal:dashboard"))
        self.assertTrue(first.context["show_welcome"])
        self.client.post(reverse("portal:welcome_done"))
        case.refresh_from_db()
        self.assertIsNotNone(case.welcomed_at)
        second = self.client.get(reverse("portal:dashboard"))
        self.assertFalse(second.context["show_welcome"])
        self.assertContains(second, "Show the introduction")     # can still be reopened

    def test_welcome_wording_fits_the_package(self):
        self.review_case()
        self.assertContains(self.client.get(reverse("portal:dashboard")),
                            "A licensed attorney reviews your form and documents")

    # -- step navigation -----------------------------------------------------

    def test_step_pages_have_back_and_next_buttons(self):
        case = self.review_case()
        steps = list(case.steps.order_by("template__order"))
        fourth = steps[3]                                        # the attorney meeting
        page = self.client.get(reverse("portal:step", args=[fourth.id]))
        self.assertContains(page, "Step 4 of 9")
        self.assertContains(page, "Back to step 3")
        self.assertContains(page, "Next: step 5")

    def test_first_step_goes_back_to_the_case(self):
        case = self.review_case()
        first = case.steps.order_by("template__order").first()
        page = self.client.get(reverse("portal:step", args=[first.id]))
        self.assertNotContains(page, "Back to step")
        self.assertContains(page, "Back to your case")

    def test_step_numbers_have_no_gaps_when_a_package_skips_a_step(self):
        diy = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        case = self.paid_case(diy, email="diy@example.com")
        case.steps.update(status="available")
        file_step = case.steps.get(template__requires_review_to_unlock=True)
        page = self.client.get(reverse("portal:step", args=[file_step.id]))
        self.assertContains(page, "Step 4 of 8")                 # template order is 5; DIY skips step 4

    def test_documents_and_application_pages_have_the_same_navigation(self):
        self.review_case()
        documents = self.client.get(reverse("portal:documents"))
        self.assertContains(documents, "Back to your case")
        self.assertContains(documents, "Step 3 of 9")
        self.assertContains(documents, "Back to step 2")
        self.assertContains(documents, "Next: step 4")
        application = self.client.get(reverse("portal:application"))
        self.assertContains(application, "Step 2 of 9")
        self.assertContains(application, "Next: step 3")

    def test_packet_button_goes_to_the_file_step_itself(self):
        diy = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        case = self.paid_case(diy, email="diy@example.com")
        self.add_doc(case, "n400.pdf", form_code="N-400")
        self.add_doc(case, "card.pdf", order=1)
        services.self_certify(case)
        file_step = case.steps.get(template__requires_review_to_unlock=True)
        page = self.client.get(reverse("portal:packet"))
        self.assertContains(page, reverse("portal:step", args=[file_step.id]))

    # -- small fixes ---------------------------------------------------------

    def test_dashboard_does_not_show_a_case_number(self):
        self.review_case()
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), "Case #")

    def test_header_buttons_share_one_style(self):
        self.review_case()
        signed_in = self.client.get(reverse("home"))
        self.assertContains(signed_in, 'class="lang" href="/account/">My case</a>')
        self.client.logout()
        signed_out = self.client.get(reverse("home"))
        self.assertContains(signed_out, 'class="lang" href="/account/login/">Log in</a>')

    def test_logo_image_is_in_both_headers(self):
        self.review_case()
        for name in ("home", "portal:dashboard"):
            self.assertContains(self.client.get(reverse(name)), "img/logo-mark")



class TimelineTests(TwoApplicationsBase):
    """Your Case shows the steps as one timeline, numbered without gaps."""

    def test_numbers_have_no_gaps_and_only_the_current_step_has_a_button(self):
        import re
        package = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        case = self.paid_case(package)
        first = case.steps.order_by("template__order").first()
        first.status = "complete"
        first.completed_at = timezone.now()
        first.save()
        html = self.client.get(reverse("portal:dashboard")).content.decode()
        dots = re.findall(r'class="t-dot">([^<]+)<', html)
        self.assertEqual(len(dots), case.steps.count())
        self.assertEqual(dots[0], "\u2713")
        self.assertEqual(dots[1:], [str(n) for n in range(2, len(dots) + 1)])
        self.assertLessEqual(html.count('class="t-box"'), 1)
        self.assertContains(self.client.get(reverse("portal:dashboard")), ">View</a>")
        self.assertNotIn("Review this step", html)


class ApplicationPagePolishTests(TwoApplicationsBase):
    """The public application page lists its steps and its official forms."""

    def test_application_page_lists_the_forms_involved(self):
        call_command("seed_official_forms", verbosity=0)
        page = self.client.get(reverse("application_detail", args=[self.n400.slug]))
        self.assertContains(page, "The forms involved.")
        self.assertContains(page, "Application for Naturalization")
        self.assertContains(page, 'class="inc-list"')

    def test_application_page_without_forms_hides_the_section(self):
        self.n400.official_forms.all().delete()
        page = self.client.get(reverse("application_detail", args=[self.n400.slug]))
        self.assertNotContains(page, "The forms involved.")
