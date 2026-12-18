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
        self.assertContains(response, "One flat price")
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
        self.assertContains(response, "One flat price")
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
        self.assertContains(response, reverse("quiz:start"))     # one "Start here", not one per card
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
        self.assertEqual(message.subject, "Your documents need changes")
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
    """The public application page: step titles only, and no list of forms
    (the document checklist is part of what clients pay for)."""

    def test_application_page_shows_step_titles_without_descriptions_or_forms(self):
        call_command("seed_official_forms", verbosity=0)
        page = self.client.get(reverse("application_detail", args=[self.n400.slug]))
        self.assertContains(page, 'class="inc-list"')
        first = self.n400.step_templates.order_by("order").first()
        self.assertContains(page, first.title)
        self.assertNotContains(page, first.description)
        self.assertNotContains(page, "The forms involved.")
        self.assertNotContains(page, 'class="form-rows"')

    def test_enhanced_card_mentions_the_study_program_only_for_citizenship(self):
        page = self.client.get(reverse("application_detail", args=[self.n400.slug]))
        self.assertContains(page, "Study program for the civics test")
        page = self.client.get(reverse("application_detail", args=[self.i90.slug]))
        self.assertNotContains(page, "Study program for the civics test")

    def test_services_are_listed_as_rows_that_open_the_detail_page(self):
        for name in ("home", "applications"):
            page = self.client.get(reverse(name))
            self.assertContains(page, 'class="svc-row"')
            self.assertNotContains(page, "How it works &amp; pricing")
            self.assertNotContains(page, "How it works &amp; packages")


class NewServicesBase(TwoApplicationsBase):
    """DACA renewal and the I-765 work permit (December 2026)."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        call_command("seed_daca")
        call_command("seed_i765")
        cls.daca = ApplicationType.objects.get(code="DACA")
        cls.i765 = ApplicationType.objects.get(code="I-765")

    def take_quiz(self, slug, answers):
        """Answer a quiz by (words in the question -> option value)."""
        self.client.get(reverse("quiz:begin_app", args=[slug]))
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

    def finish_quiz(self, slug, answers):
        self.take_quiz(slug, answers)
        self.client.post(reverse("quiz:contact"), {
            "first_name": "Ana", "last_name": "Reyes",
            "email": "ana@example.com", "phone": "5125550100",
        })
        return Lead.objects.latest("created_at")

    DACA_CLEAN = {
        "approved for daca before": "current", "when does your daca expire": "soon",
        "arrested": "no", "left the united states": "no",
        "immigration court": "no", "how much help": "unsure",
    }
    I765_CLEAN = {
        "which of these describes you": "pending_green_card", "arrested": "no",
        "immigration court": "no", "how much help": "unsure",
    }


class NewServicesTests(NewServicesBase):
    def test_each_has_three_packages_with_the_firms_prices(self):
        def prices(app):
            return [(p.price_cents, p.regular_price_cents) for p in
                    Package.objects.filter(application_type=app).order_by("tier__level")]
        self.assertEqual(prices(self.daca), [(15000, 19900), (37500, 69500), (75000, 149900)])
        self.assertEqual(prices(self.i765), [(12500, 18500), (32500, 54500), (60000, 136000)])

    def test_attorney_review_is_the_recommended_package(self):
        for app in (self.daca, self.i765):
            recommended = Package.objects.filter(application_type=app, is_recommended=True)
            self.assertEqual([p.tier.level for p in recommended], [Tier.Level.REVIEW])

    def test_seeds_are_repeatable_and_keep_admin_prices(self):
        package = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY)
        package.price_cents = 19900
        package.regular_price_cents = None
        package.save()
        call_command("seed_daca")
        package.refresh_from_db()
        self.assertEqual((package.price_cents, package.regular_price_cents), (19900, None))
        self.assertEqual(Package.objects.filter(application_type=self.daca).count(), 3)
        call_command("seed_daca", set_prices=True)
        package.refresh_from_db()
        self.assertEqual((package.price_cents, package.regular_price_cents), (15000, 19900))

    def test_application_page_shows_intro_price_and_recommended(self):
        page = self.client.get(reverse("application_detail", args=["daca-renewal"]))
        self.assertContains(page, "$695")
        self.assertContains(page, "$375")
        self.assertContains(page, "Introductory price")
        self.assertContains(page, ">Recommended<")
        self.assertContains(page, "do not include government filing fees")
        # The older services have no introductory price.
        page = self.client.get(reverse("application_detail", args=["green-card"]))
        self.assertNotContains(page, "Introductory price")

    def test_both_appear_on_the_start_here_chooser(self):
        page = self.client.get(reverse("quiz:start"))
        self.assertContains(page, "Renew my DACA")
        self.assertContains(page, "Get or renew my work permit")

    # -- quiz ------------------------------------------------------------------

    def test_first_time_daca_is_stopped(self):
        self.take_quiz("daca-renewal", {"approved for daca before": "never"})
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])

    def test_not_sure_gets_the_recommended_attorney_review(self):
        lead = self.finish_quiz("daca-renewal", self.DACA_CLEAN)
        self.assertEqual(lead.recommended_package.tier.level, Tier.Level.REVIEW)
        self.assertEqual(lead.recommended_package.application_type, self.daca)

    def test_choosing_diy_is_respected_when_nothing_is_flagged(self):
        lead = self.finish_quiz("daca-renewal", dict(self.DACA_CLEAN, **{"how much help": "diy"}))
        self.assertEqual(lead.recommended_package.tier.level, Tier.Level.DIY)

    def test_an_arrest_pushes_daca_to_full_service(self):
        lead = self.finish_quiz("daca-renewal", dict(
            self.DACA_CLEAN, **{"arrested": "yes", "how much help": "diy"}))
        self.assertEqual(lead.recommended_package.tier.level, Tier.Level.FULL_SERVICE)

    def test_work_permit_sends_daca_holders_to_daca_renewal(self):
        self.take_quiz("work-permit", {"which of these describes you": "daca"})
        self.assertTrue(self.client.session[SESSION_KEY]["disqualified"])
        self.assertContains(self.client.get(reverse("quiz:result")), "DACA Renewal")

    def test_work_permit_clean_answers_recommend_attorney_review(self):
        lead = self.finish_quiz("work-permit", self.I765_CLEAN)
        self.assertEqual(lead.recommended_package.tier.level, Tier.Level.REVIEW)

    # -- portal ----------------------------------------------------------------

    def test_daca_diy_case_has_no_meeting_step_and_three_forms(self):
        package = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY)
        case = self.paid_case(package)
        titles = [s.template.title for s in case.steps.order_by("template__order")]
        self.assertNotIn("Meet with your attorney", titles)
        self.assertEqual(len(titles), 6)
        self.assertEqual(self.client.get(reverse("portal:dashboard")).status_code, 200)
        case.steps.update(status="available")
        page = self.client.get(reverse("portal:application"))
        for code in ("I-821D", "I-765", "I-765WS"):
            self.assertContains(page, code)
        self.assertEqual(self.client.get(reverse("portal:documents")).status_code, 200)
        self.assertEqual(self.client.get(reverse("portal:forms")).status_code, 200)

    def test_work_permit_review_case_and_filing_guide(self):
        package = Package.objects.get(application_type=self.i765, tier__level=Tier.Level.REVIEW)
        case = self.paid_case(package)
        self.assertEqual(case.steps.count(), 7)
        pdf = packet_guide.build_guide_pdf(case)
        self.assertTrue(bytes(pdf[:4]) == b"%PDF")
        for app_case, title in ((case, "work permit"),):
            self.assertIn(title, packet_guide._profile(app_case)["title"])


class UpgradeTests(NewServicesBase):
    """A client can move up to a higher package by paying the difference."""

    def daca_case(self, level):
        package = Package.objects.get(application_type=self.daca, tier__level=level)
        return self.paid_case(package)

    def pay_upgrade(self, case, level, session_id="cs_test_upgrade"):
        target = Package.objects.get(application_type=case.application_type, tier__level=level)
        fake = mock.Mock(id=session_id, url="https://stripe.example/pay")
        with mock.patch("stripe.checkout.Session.create", return_value=fake) as create:
            response = self.client.post(reverse("portal:upgrade"),
                                        {"package": target.id, "acknowledge": "yes"})
        return target, create, response

    def confirm(self, session_id="cs_test_upgrade"):
        _fulfill({"id": session_id, "payment_status": "paid", "payment_intent": "pi_up"})

    def test_the_page_offers_higher_packages_at_the_price_difference(self):
        case = self.daca_case(Tier.Level.DIY)
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertContains(dashboard, "Want more help?")
        self.assertContains(dashboard, "Attorney Review</strong> for $225")
        page = self.client.get(reverse("portal:upgrade"))
        self.assertContains(page, "Attorney Review")
        self.assertContains(page, "$225")          # 375 - 150
        self.assertContains(page, "$600")          # 750 - 150
        self.assertEqual(services.upgrade_options(case)[0][1], 22500)

    def test_stripe_is_charged_only_the_difference(self):
        case = self.daca_case(Tier.Level.DIY)
        target, create, response = self.pay_upgrade(case, Tier.Level.REVIEW)
        self.assertEqual(response.status_code, 302)
        item = create.call_args.kwargs["line_items"][0]["price_data"]
        self.assertEqual(item["unit_amount"], 22500)
        payment = Payment.objects.get(stripe_checkout_session_id="cs_test_upgrade")
        self.assertEqual((payment.amount_cents, payment.upgrade_for, payment.package),
                         (22500, case, target))
        # Nothing changes until Stripe confirms.
        case.refresh_from_db()
        self.assertEqual(case.package.tier.level, Tier.Level.DIY)

    def test_the_box_must_be_ticked(self):
        case = self.daca_case(Tier.Level.DIY)
        target = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW)
        with mock.patch("stripe.checkout.Session.create") as create:
            page = self.client.post(reverse("portal:upgrade"), {"package": target.id})
        create.assert_not_called()
        self.assertContains(page, "non-refundable")
        self.assertFalse(Payment.objects.filter(upgrade_for=case).exists())

    def test_confirmed_upgrade_changes_the_package_and_adds_the_meeting_step(self):
        case = self.daca_case(Tier.Level.DIY)
        self.assertEqual(case.steps.count(), 6)
        self.pay_upgrade(case, Tier.Level.REVIEW)
        self.confirm()
        self.confirm()                               # Stripe retries: no double effect
        case.refresh_from_db()
        self.assertEqual(case.package.tier.level, Tier.Level.REVIEW)
        self.assertEqual(case.steps.count(), 7)
        meeting = case.steps.get(template__requires_attorney_meeting=True)
        self.assertEqual(meeting.status, "locked")
        self.assertEqual(Case.objects.filter(client=case.client).count(), 1)
        self.assertTrue(case.messages.filter(subject__icontains="upgraded").exists())
        done = self.client.get(reverse("portal:upgrade_done") + "?session_id=cs_test_upgrade")
        self.assertContains(done, "You now have Attorney Review")
        self.assertEqual(self.client.get(reverse("portal:dashboard")).status_code, 200)

    def test_self_certified_work_goes_back_for_attorney_review(self):
        case = self.daca_case(Tier.Level.DIY)
        case.steps.filter(template__order__lt=3).update(status="complete", completed_at=timezone.now())
        gate = case.steps.get(template__is_document_gate=True)
        gate.status = "available"
        gate.save()
        services.self_certify(case)
        case.refresh_from_db()
        file_step = case.steps.get(template__requires_review_to_unlock=True)
        self.assertEqual((case.status, file_step.status), ("active", "available"))
        self.pay_upgrade(case, Tier.Level.REVIEW)
        self.confirm()
        case.refresh_from_db()
        file_step.refresh_from_db()
        gate.refresh_from_db()
        self.assertEqual(case.status, "gathering")
        self.assertEqual(gate.status, "available")
        self.assertEqual(file_step.status, "locked")

    def test_no_upgrade_after_filing_or_from_the_top_package(self):
        case = self.daca_case(Tier.Level.FULL_SERVICE)
        self.assertEqual(services.upgrade_options(case), [])
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), "Want more help?")

    def test_no_upgrade_once_the_application_is_filed(self):
        case = self.daca_case(Tier.Level.DIY)
        case.steps.filter(template__requires_review_to_unlock=True).update(status="complete")
        self.assertEqual(services.upgrade_options(case), [])

    def test_another_clients_package_cannot_be_chosen(self):
        case = self.daca_case(Tier.Level.DIY)
        other = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.FULL_SERVICE)
        with mock.patch("stripe.checkout.Session.create") as create:
            self.client.post(reverse("portal:upgrade"), {"package": other.id, "acknowledge": "yes"})
        create.assert_not_called()


class DecemberFollowUpTests(TwoApplicationsBase):
    """Notes after the Dec 5 test round: the form button, revision notices,
    and Study Resources open to everyone."""

    review_case = MessagesAndNavigationTests.review_case
    add_doc = MessagesAndNavigationTests.add_doc
    submit_documents = MessagesAndNavigationTests.submit_documents

    def test_completing_the_form_step_goes_to_the_next_step(self):
        case = self.review_case()
        self.add_doc(case, "n400.pdf", form_code="N-400")
        page = self.client.get(reverse("portal:application"))
        self.assertContains(page, "Mark this step complete")
        self.assertNotContains(page, "My form is ready")
        response = self.client.post(reverse("portal:application"), {"action": "complete"})
        gate = case.steps.get(template__is_document_gate=True)
        self.assertRedirects(response, reverse("portal:step", args=[gate.id]),
                             fetch_redirect_response=False)

    def test_editing_one_document_to_needs_revision_notifies_the_client(self):
        case = self.review_case()
        self.submit_documents(case)
        doc = case.documents.filter(category__is_form=False).first()
        staff = User.objects.create_superuser("boss@example.com", "boss@example.com", "Str0ng!Pass")
        self.client.force_login(staff)
        mail.outbox.clear()
        before = case.messages.count()
        self.client.post(reverse("admin:cases_document_change", args=[doc.id]), {
            "status": "needs_revision", "review_note": "The photo is blurry.",
            "reviewed_by": "", "reviewed_at_0": "", "reviewed_at_1": "",
        })
        doc.refresh_from_db()
        self.assertEqual(doc.status, "needs_revision")
        self.assertEqual(case.messages.count(), before + 1)
        newest = case.messages.order_by("-created_at").first()
        self.assertIn("blurry", newest.body)
        self.assertEqual(len(mail.outbox), 1)
        # Saving again without changing anything does not notify twice.
        self.client.post(reverse("admin:cases_document_change", args=[doc.id]), {
            "status": "needs_revision", "review_note": "The photo is blurry.",
            "reviewed_by": doc.reviewed_by_id or "", "reviewed_at_0": "", "reviewed_at_1": "",
        })
        self.assertEqual(case.messages.count(), before + 1)

    def test_returning_a_case_to_the_client_posts_a_message(self):
        case = self.review_case()
        self.submit_documents(case)
        doc = case.documents.filter(category__is_form=False).first()
        doc.status, doc.review_note = "needs_revision", "Wrong year."
        doc.save()
        before = case.messages.count()
        services.return_for_changes(case)
        self.assertEqual(case.messages.count(), before + 1)
        newest = case.messages.order_by("-created_at").first()
        self.assertEqual(newest.subject, "Your documents need changes")
        self.assertIn("Wrong year.", newest.body)
        self.assertContains(self.client.get(reverse("portal:dashboard")), "Your documents need changes")

    def test_study_resources_are_open_to_every_package_at_any_step(self):
        package = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        self.paid_case(package, email="diy@example.com")     # brand new case, step 1
        page = self.client.get(reverse("portal:resources"))
        self.assertContains(page, "You can start studying any time")
        self.assertContains(page, "128 civics questions")
        self.assertContains(page, "Civics practice test")
        self.assertContains(page, "See upgrade options")


class DecemberNotesTests(NewServicesBase):
    """Dec 5 evening notes: several services per client, a second upgrade,
    and clearer buttons on the File and interview steps."""

    def buy(self, user, package, session_id):
        payment = Payment.objects.create(user=user, package=package,
                                         amount_cents=package.price_cents,
                                         stripe_checkout_session_id=session_id)
        _fulfill({"id": session_id, "payment_status": "paid", "payment_intent": "pi"})
        return Case.objects.get(client=user, application_type=package.application_type)

    def test_a_client_can_buy_a_second_service_and_switch_between_them(self):
        n400 = Package.objects.get(application_type=self.n400, tier__level=Tier.Level.DIY)
        first = self.paid_case(n400)
        user = first.client
        # Go through checkout for DACA while logged in.
        self.finish_quiz("daca-renewal", self.DACA_CLEAN)
        self.client.force_login(user)
        daca = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY)
        session = self.client.session
        session["checkout"] = {"package_id": daca.id}
        session.save()
        page = self.client.get(reverse("checkout:pay"))
        self.assertEqual(page.status_code, 200)            # not bounced to the portal
        second = self.buy(user, daca, "cs_second")
        self.assertEqual(user.cases.count(), 2)

        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertEqual(dashboard.context["case"], second)       # newest by default
        self.assertContains(dashboard, "Your services")
        self.client.get(reverse("portal:switch_case", args=[first.id]))
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertEqual(dashboard.context["case"], first)
        self.assertEqual(self.client.get(reverse("portal:documents")).context["case"], first)

    def test_the_same_service_cannot_be_bought_twice(self):
        daca = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY)
        case = self.paid_case(daca)
        session = self.client.session
        session["checkout"] = {"package_id": Package.objects.get(
            application_type=self.daca, tier__level=Tier.Level.REVIEW).id}
        session.save()
        self.assertRedirects(self.client.get(reverse("checkout:pay")), reverse("portal:dashboard"))
        self.assertEqual(case.client.cases.count(), 1)

    def test_another_clients_case_cannot_be_opened(self):
        mine = self.paid_case(Package.objects.get(application_type=self.daca,
                                                  tier__level=Tier.Level.DIY))
        other = self.paid_case(Package.objects.get(application_type=self.i765,
                                                   tier__level=Tier.Level.DIY),
                               email="other@example.com")
        self.assertEqual(self.client.get(reverse("portal:switch_case", args=[mine.id])).status_code, 404)
        self.assertEqual(self.client.get(reverse("portal:dashboard")).context["case"], other)

    def test_one_service_shows_no_switcher(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), "Your services")

    def test_after_one_upgrade_the_next_package_is_still_offered(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca,
                                                  tier__level=Tier.Level.DIY))
        review = Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW)
        services.apply_upgrade(case, review)
        case.refresh_from_db()
        options = services.upgrade_options(case)
        self.assertEqual([(p.tier.level, d) for p, d in options], [(Tier.Level.FULL_SERVICE, 37500)])
        dashboard = self.client.get(reverse("portal:dashboard"))
        self.assertContains(dashboard, "Full Service</strong> for $375")

    def test_file_step_has_a_filing_packet_button(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca,
                                                  tier__level=Tier.Level.DIY))
        case.steps.filter(template__order__lt=3).update(status="complete", completed_at=timezone.now())
        gate = case.steps.get(template__is_document_gate=True)
        gate.status = "available"
        gate.save()
        for category in case.application_type.document_categories.filter(is_required=True):
            Document.objects.create(case=case, category=category, original_filename="a.pdf",
                                    file="x/a.pdf", size_bytes=1, status="uploaded")
        services.self_certify(case)
        file_step = case.steps.get(template__requires_review_to_unlock=True)
        page = self.client.get(reverse("portal:step", args=[file_step.id]))
        self.assertContains(page, "Open my filing packet")

    def test_interview_step_links_to_the_study_program(self):
        case = self.paid_case(Package.objects.get(application_type=self.n400,
                                                  tier__level=Tier.Level.ENHANCED))
        step = case.steps.get(template__is_study_step=True)
        step.status = "available"
        step.save()
        page = self.client.get(reverse("portal:step", args=[step.id]))
        self.assertContains(page, "Open the study materials")
        self.assertNotContains(page, "interview prep with your attorney")

    def test_interview_step_for_diy_links_to_materials_only(self):
        case = self.paid_case(Package.objects.get(application_type=self.n400,
                                                  tier__level=Tier.Level.DIY))
        step = case.steps.get(template__is_study_step=True)
        step.status = "available"
        step.save()
        page = self.client.get(reverse("portal:step", args=[step.id]))
        self.assertNotContains(page, "Open my study program")
        self.assertContains(page, "Open the study materials")


class EmailAndNoticeTests(NewServicesBase):
    """Dec 6: branded emails with a PDF receipt, and one notice per event."""

    review_case = MessagesAndNavigationTests.review_case
    add_doc = MessagesAndNavigationTests.add_doc
    submit_documents = MessagesAndNavigationTests.submit_documents

    def test_receipt_email_is_branded_and_carries_a_pdf_receipt(self):
        mail.outbox.clear()
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        receipt = next(m for m in mail.outbox if "receipt" in m.subject)
        html = receipt.alternatives[0][0]
        self.assertIn('src="cid:', html)
        self.assertIn("Open my portal", html)
        self.assertIn("/portal/", html)
        self.assertIn("Amount charged", receipt.body)             # plain-text version kept
        pdf = next(a for a in receipt.attachments
                   if isinstance(a, tuple) and str(a[0]).endswith(".pdf"))
        name, content, mime = pdf[:3]
        self.assertTrue(name.startswith("LexImmigrate-receipt-LX-") and name.endswith(".pdf"))
        self.assertEqual(mime, "application/pdf")
        self.assertEqual(bytes(content[:4]), b"%PDF")

    def test_text_typed_by_people_is_escaped_in_the_html_email(self):
        from cases.notifications import _html_paragraphs
        self.assertEqual(_html_paragraphs("Hi <b>x</b>\n\nSecond line"),
                         ["Hi &lt;b&gt;x&lt;/b&gt;", "Second line"])

    def test_marking_several_documents_sends_one_email_and_one_message(self):
        case = self.review_case()
        self.submit_documents(case)
        docs = list(case.documents.filter(category__is_form=False)[:2])
        if len(docs) < 2:
            docs.append(self.add_doc(case, "extra.pdf", order=2))
        staff = User.objects.create_superuser("boss2@example.com", "boss2@example.com", "Str0ng!Pass")
        self.client.force_login(staff)
        mail.outbox.clear()
        before = case.messages.count()
        for doc, note in zip(docs, ("Too dark.", "Wrong year.")):
            self.client.post(reverse("admin:cases_document_change", args=[doc.id]), {
                "status": "needs_revision", "review_note": note,
                "reviewed_by": "", "reviewed_at_0": "", "reviewed_at_1": "",
            })
        case.refresh_from_db()
        self.assertEqual(case.status, "gathering")                # checklist reopened
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(case.messages.count(), before + 1)
        newest = case.messages.order_by("-created_at").first()
        self.assertIn("Too dark.", newest.body)
        self.assertIn("Wrong year.", newest.body)                 # list was updated in place

    def test_approval_sends_one_email_that_mentions_the_filing_packet(self):
        case = self.review_case()
        self.submit_documents(case)
        mail.outbox.clear()
        services.pass_review(case)
        subjects = [m.subject for m in mail.outbox]
        self.assertEqual(subjects.count("Your documents have been approved"), 1)
        self.assertNotIn("Your filing packet is ready", subjects)

    def test_attorney_review_is_recommended_on_citizenship_and_green_card(self):
        call_command("seed_catalog", verbosity=0)
        call_command("seed_i90", verbosity=0)
        for app in (self.n400, self.i90):
            levels = [p.tier.level for p in Package.objects.filter(application_type=app,
                                                                   is_recommended=True)]
            self.assertEqual(levels, [Tier.Level.REVIEW])
        self.assertFalse(Package.objects.filter(application_type__code="FOIA",
                                                is_recommended=True).exists())

    def test_step_text_becomes_real_lists(self):
        from portal.templatetags.step_text import step_html
        html = step_html("Intro line.\n\n1. First\n2. Second\n\n- A\n- B")
        self.assertEqual(html, "<p>Intro line.</p><ol><li>First</li><li>Second</li></ol>"
                               "<ul><li>A</li><li>B</li></ul>")



class StepTextAndEmailWrapTests(TestCase):
    def test_a_heading_line_followed_by_bullets_becomes_a_paragraph_and_a_list(self):
        from portal.templatetags.step_text import step_html
        self.assertEqual(step_html("Covers:\n- A\n- B"), "<p>Covers:</p><ul><li>A</li><li>B</li></ul>")

    def test_wrapped_email_lines_flow_but_short_lines_keep_their_row(self):
        from cases.notifications import _html_paragraphs
        text = ("This sentence is long enough that the text file wrapped it onto\n"
                "a second line.\n\nAmount: $5\nDate: today")
        self.assertEqual(_html_paragraphs(text), [
            "This sentence is long enough that the text file wrapped it onto a second line.",
            "Amount: $5<br>Date: today"])


class FinishTests(NewServicesBase):
    """The closing page: asks the decision, and celebrates an approval."""

    def finished_case(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca,
                                                  tier__level=Tier.Level.DIY))
        case.steps.update(status="complete", completed_at=timezone.now())
        return case

    def test_completing_the_last_step_opens_the_closing_page(self):
        case = self.finished_case()
        last = case.steps.order_by("-template__order").first()
        last.status = "available"
        last.save()
        response = self.client.post(reverse("portal:step", args=[last.id]), {"action": "complete"})
        self.assertRedirects(response, reverse("portal:finish"))
        self.assertContains(self.client.get(reverse("portal:finish")), "what did the government decide?")

    def test_reporting_an_approval_is_saved_and_celebrated(self):
        case = self.finished_case()
        self.client.post(reverse("portal:finish"), {"outcome": "approved"})
        case.refresh_from_db()
        self.assertEqual(case.outcome, "approved")
        self.assertIsNotNone(case.outcome_reported_at)
        page = self.client.get(reverse("portal:finish"))
        self.assertContains(page, "Congratulations, Ana")
        self.assertContains(page, 'id="confetti"')
        self.assertContains(self.client.get(reverse("portal:dashboard")), "You told us: <strong>Approved</strong>")

    def test_a_denial_gets_a_kind_message_and_no_confetti(self):
        case = self.finished_case()
        self.client.post(reverse("portal:finish"), {"outcome": "denied"})
        page = self.client.get(reverse("portal:finish"))
        self.assertContains(page, "We are sorry to hear that")
        self.assertNotContains(page, 'id="confetti"')

    def test_waiting_can_be_updated_later_and_junk_is_ignored(self):
        case = self.finished_case()
        self.client.post(reverse("portal:finish"), {"outcome": "waiting"})
        self.assertContains(self.client.get(reverse("portal:finish") + "?change=1"),
                            "what did the government decide?")
        self.client.post(reverse("portal:finish"), {"outcome": "nonsense"})
        case.refresh_from_db()
        self.assertEqual(case.outcome, "waiting")

    def test_closing_page_is_closed_until_every_step_is_done(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        self.assertRedirects(self.client.get(reverse("portal:finish")), reverse("portal:dashboard"))

    def test_scheduler_is_prefilled_with_the_clients_name_and_email(self):
        self.paid_case(Package.objects.get(application_type=self.daca,
                                           tier__level=Tier.Level.REVIEW))
        page = self.client.get(reverse("portal:appointments"))
        self.assertContains(page, "firstName=Ana")
        self.assertContains(page, "email=ana%40example.com")


class AcuityTests(NewServicesBase):
    """Upcoming appointments read from Acuity (the network call is faked)."""

    ROWS = [
        {"datetime": "2099-01-05T14:00:00-0600", "type": "Attorney meeting", "calendar": "Yohana",
         "email": "ana@example.com", "confirmationPage": "https://acuity.example/manage/1"},
        {"datetime": "2001-01-05T14:00:00-0600", "type": "Old", "email": "ana@example.com"},
        {"datetime": "2099-02-01T09:00:00-0600", "type": "Someone else", "email": "x@example.com"},
        {"datetime": "2099-03-01T09:00:00-0600", "type": "Canceled", "email": "ana@example.com",
         "canceled": True},
    ]

    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_nothing_is_requested_until_the_keys_are_set(self):
        from cases import acuity
        with mock.patch("cases.acuity.requests.get") as get:
            self.assertEqual(acuity.upcoming_for("ana@example.com"), [])
        get.assert_not_called()

    def rows(self, *extra):
        now = timezone.now().strftime("%Y-%m-%dT%H:%M:%S%z")
        base = [
            {"id": 1, "datetime": "2099-01-05T14:00:00-0600", "datetimeCreated": now,
             "type": "Attorney meeting", "calendar": "Yohana", "email": "ana@example.com",
             "confirmationPage": "https://acuity.example/manage/1"},
            # booked long before the client bought anything: not counted
            {"id": 2, "datetime": "2001-01-05T14:00:00-0600", "datetimeCreated": "2001-01-01T09:00:00-0600",
             "type": "Old", "email": "ana@example.com"},
            {"id": 3, "datetime": "2099-02-01T09:00:00-0600", "datetimeCreated": now,
             "type": "Someone else", "email": "x@example.com"},
            {"id": 4, "datetime": "2099-03-01T09:00:00-0600", "datetimeCreated": now,
             "type": "Canceled", "email": "ana@example.com", "canceled": True},
        ]
        return base + list(extra)

    def get_page(self, rows, url=None):
        from django.core.cache import cache
        cache.clear()
        fake = mock.Mock(json=lambda: rows, raise_for_status=lambda: None)
        with mock.patch("cases.acuity.requests.get", return_value=fake) as get:
            page = self.client.get(url or reverse("portal:appointments"))
        return page, get

    def review_case(self):
        return self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW))

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_only_this_clients_meetings_booked_after_buying_count(self):
        case = self.review_case()
        page, get = self.get_page(self.rows())
        self.assertEqual(get.call_args.kwargs["params"]["email"], "ana@example.com")
        mt = page.context["mt"]
        self.assertEqual(len(mt["upcoming"]), 1)
        self.assertEqual(mt["used"], 1)
        self.assertEqual(mt["remaining"], case.package.tier.included_meetings - 1)
        self.assertContains(page, "Monday, January 5")
        self.assertContains(page, "Reschedule or cancel")
        self.assertContains(page, "meeting")
        self.assertNotContains(page, "Someone else")
        self.assertNotContains(page, "Old")

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_scheduler_hides_once_every_included_meeting_is_booked(self):
        case = self.review_case()
        included = case.package.tier.included_meetings
        now = timezone.now().strftime("%Y-%m-%dT%H:%M:%S%z")
        extra = [{"id": 100 + i, "datetime": f"2099-0{i + 4}-01T09:00:00-0600", "datetimeCreated": now,
                  "type": "Attorney meeting", "email": "ana@example.com"} for i in range(included)]
        page, _ = self.get_page(self.rows(*extra))
        self.assertTrue(page.context["used_up"])
        self.assertContains(page, "booked all the meetings")
        self.assertNotContains(page, "schedule.php")

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_a_canceled_meeting_gives_the_meeting_back(self):
        case = self.review_case()
        self.get_page(self.rows())
        self.assertEqual(case.meetings.filter(canceled=False).count(), 1)
        page, _ = self.get_page([r for r in self.rows() if r["id"] != 1])
        self.assertEqual(page.context["mt"]["used"], 0)
        self.assertTrue(case.meetings.get(acuity_id="1").canceled)

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_a_past_meeting_is_shown_as_done(self):
        case = self.review_case()
        from cases.models import AttorneyMeeting
        AttorneyMeeting.objects.create(case=case, acuity_id="9", starts_at=timezone.now() - timezone.timedelta(days=3),
                                       kind="Attorney meeting")
        past = {"id": 9, "datetime": (timezone.now() - timezone.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S%z"),
                "datetimeCreated": "2001-01-01T09:00:00-0600", "type": "Attorney meeting", "email": "ana@example.com"}
        page, _ = self.get_page(self.rows(past))
        self.assertEqual(len(page.context["mt"]["past"]), 1)
        self.assertContains(page, "mt-item done")
        self.assertContains(page, "✓ Done")

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_each_meeting_belongs_to_the_service_it_was_booked_from(self):
        first = self.review_case()
        self.get_page(self.rows())                              # booked while on DACA
        self.assertEqual(first.meetings.count(), 1)
        second_pkg = Package.objects.get(application_type=self.i765, tier__level=Tier.Level.REVIEW)
        payment = Payment.objects.create(user=first.client, package=second_pkg, amount_cents=second_pkg.price_cents,
                                         stripe_checkout_session_id="cs_test_second")
        _fulfill({"id": "cs_test_second", "payment_status": "paid", "payment_intent": "pi_2"})
        second = Case.objects.get(client=first.client, application_type=self.i765)
        self.client.get(reverse("portal:switch_case", args=[second.id]))
        page, _ = self.get_page(self.rows())
        self.assertEqual(page.context["mt"]["used"], 0)          # still DACA's meeting
        self.assertEqual(second.meetings.count(), 0)

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_meeting_step_shows_the_booking_instead_of_the_scheduler(self):
        case = self.review_case()
        step = case.steps.filter(template__requires_attorney_meeting=True).first()
        if not step:
            self.skipTest("No meeting step in this service")
        step.status = "available"; step.save()
        page, _ = self.get_page(self.rows(), reverse("portal:step", args=[step.id]))
        self.assertContains(page, "You're booked")
        self.assertNotContains(page, "schedule.php")

    @override_settings(ACUITY_USER_ID="123", ACUITY_API_KEY="k")
    def test_the_portal_still_works_when_acuity_fails(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW))
        with mock.patch("cases.acuity.requests.get", side_effect=RuntimeError("down")):
            self.assertEqual(self.client.get(reverse("portal:appointments")).status_code, 200)
            self.assertEqual(self.client.get(reverse("portal:dashboard")).status_code, 200)


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="lex-test-media-"))
class Dec7NotesTests(NewServicesBase):
    """Dec 7 notes: step layout, sidebar, study flow, email logo, clean-up."""

    def test_sidebar_reads_my_case_then_my_forms_then_my_documents(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        html = self.client.get(reverse("portal:dashboard")).content.decode()
        order = [html.index(label) for label in
                 (">My Case<", ">My Forms<", ">My Documents<", ">Download Forms<")]
        self.assertEqual(order, sorted(order))
        self.assertNotIn(">Your Case<", html)

    def test_complete_button_sits_in_the_bottom_bar(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        first = case.steps.order_by("template__order").first()
        html = self.client.get(reverse("portal:step", args=[first.id])).content.decode()
        self.assertIn('class="doc-submit"', html)
        self.assertGreater(html.index("Mark this step complete"), html.index('class="step-card"'))
        self.assertNotIn('class="step-side"', html)

    def test_study_flow_step_to_materials_to_program_and_back(self):
        case = self.paid_case(Package.objects.get(application_type=self.n400,
                                                  tier__level=Tier.Level.ENHANCED))
        step = case.steps.get(template__is_study_step=True)
        step.status = "available"
        step.save()
        page = self.client.get(reverse("portal:step", args=[step.id]))
        self.assertContains(page, "Open the study materials")
        self.assertNotContains(page, "Open my study program")
        materials = self.client.get(reverse("portal:resources"))
        self.assertContains(materials, reverse("portal:step", args=[step.id]))
        self.assertContains(materials, reverse("study:home"))
        self.assertContains(materials, "Writing test word list")
        program = self.client.get(reverse("study:home"))
        self.assertContains(program, "Back to the study materials")
        self.assertNotContains(program, "Back to the step")

    def test_emails_carry_the_logo_inside_them(self):
        mail.outbox.clear()
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        receipt = next(m for m in mail.outbox if "receipt" in m.subject)
        self.assertIn('src="cid:', receipt.alternatives[0][0])

    def test_records_request_finish_has_confetti(self):
        self.client.logout()
        case = self.paid_case(Package.objects.filter(application_type__code="FOIA").first()
                              or Package.objects.get(application_type=self.daca,
                                                     tier__level=Tier.Level.DIY),
                              email="foia-fin@example.com")
        if not case.application_type.firm_files:
            self.skipTest("records request not seeded in this test")
        case.steps.update(status="complete")
        self.assertContains(self.client.get(reverse("portal:finish")), 'id="confetti"')

    def test_clear_test_data_needs_the_switch_and_keeps_staff(self):
        from django.core.management.base import CommandError
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        staff = User.objects.create_user("st@example.com", "st@example.com", "Str0ng!Pass", is_staff=True)
        with self.assertRaises(CommandError):
            call_command("clear_test_data", yes=True)
        with override_settings(ALLOW_TEST_DATA_RESET=True):
            call_command("clear_test_data")                       # dry run
            self.assertEqual(Case.objects.count(), 1)
            call_command("clear_test_data", yes=True)
        self.assertEqual(Case.objects.count(), 0)
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(list(User.objects.values_list("email", flat=True)), [staff.email])
        self.assertTrue(ApplicationType.objects.filter(code="DACA").exists())


@override_settings(FIRM_NOTIFICATION_EMAIL="firm@example.com")
class Dec9NotesTests(NewServicesBase):
    """Dec 9: account settings, receipts, firm notices, study and step layout."""

    review_case = MessagesAndNavigationTests.review_case
    add_doc = MessagesAndNavigationTests.add_doc
    submit_documents = MessagesAndNavigationTests.submit_documents

    def daca_case(self, level=Tier.Level.DIY, email="ana@example.com"):
        return self.paid_case(Package.objects.get(application_type=self.daca, tier__level=level), email=email)

    def firm_mail(self):
        return [m for m in mail.outbox if m.to == ["firm@example.com"]]

    # -- account settings -------------------------------------------------------

    def test_account_page_shows_details_and_is_in_the_menu(self):
        self.daca_case()
        page = self.client.get(reverse("portal:account")).content.decode()
        self.assertIn("Account settings", page)
        self.assertIn('value="ana@example.com"', page)
        self.assertIn(reverse("portal:account"), self.client.get(reverse("portal:dashboard")).content.decode())

    def test_client_can_change_name_and_phone_without_password(self):
        case = self.daca_case()
        self.client.post(reverse("portal:account"), {
            "action": "details", "first_name": "Ana María", "last_name": "Reyes",
            "email": "ana@example.com", "phone": "5125550199"})
        case.client.refresh_from_db()
        self.assertEqual((case.client.first_name, case.client.phone), ("Ana María", "5125550199"))

    def test_changing_email_needs_the_password_and_tells_the_old_address(self):
        case = self.daca_case()
        form = {"action": "details", "first_name": "Ana", "last_name": "Reyes",
                "email": "new@example.com", "phone": ""}
        self.client.post(reverse("portal:account"), form)
        case.client.refresh_from_db()
        self.assertEqual(case.client.email, "ana@example.com")          # refused without password
        mail.outbox.clear()
        self.client.post(reverse("portal:account"), {**form, "current_password": "Str0ng!Pass"})
        case.client.refresh_from_db()
        self.assertEqual((case.client.email, case.client.username), ("new@example.com", "new@example.com"))
        self.assertTrue(any(m.to == ["ana@example.com"] and "email was changed" in m.subject for m in mail.outbox))
        self.client.logout()
        self.assertTrue(self.client.login(username="new@example.com", password="Str0ng!Pass"))

    def test_email_already_used_by_someone_else_is_refused(self):
        User.objects.create_user("taken@example.com", "taken@example.com", "x")
        case = self.daca_case()
        self.client.post(reverse("portal:account"), {
            "action": "details", "first_name": "Ana", "last_name": "Reyes",
            "email": "taken@example.com", "current_password": "Str0ng!Pass"})
        case.client.refresh_from_db()
        self.assertEqual(case.client.email, "ana@example.com")

    def test_password_change_keeps_the_client_logged_in(self):
        self.daca_case()
        self.client.post(reverse("portal:account"), {
            "action": "password", "old_password": "Str0ng!Pass",
            "new_password1": "N3w-Passw0rd!x", "new_password2": "N3w-Passw0rd!x"})
        self.assertEqual(self.client.get(reverse("portal:dashboard")).status_code, 200)
        self.client.logout()
        self.assertTrue(self.client.login(username="ana@example.com", password="N3w-Passw0rd!x"))

    def test_services_tab_lists_payments_with_receipts_only_for_the_owner(self):
        case = self.daca_case()
        payment = Payment.objects.get(case=case)
        page = self.client.get(reverse("portal:account") + "?tab=services").content.decode()
        self.assertIn(reverse("portal:receipt", args=[payment.id]), page)
        self.assertIn("Upgrade my package", page)
        pdf = self.client.get(reverse("portal:receipt", args=[payment.id]))
        self.assertEqual(pdf.content[:4], b"%PDF")
        self.daca_case(email="other@example.com")                       # someone else logs in
        self.assertEqual(self.client.get(reverse("portal:receipt", args=[payment.id])).status_code, 404)

    def test_upgrade_link_from_account_opens_the_upgrade_page_for_that_service(self):
        case = self.daca_case()
        r = self.client.get(reverse("portal:switch_case", args=[case.id]) + "?next=upgrade")
        self.assertRedirects(r, reverse("portal:upgrade"))

    def test_closing_request_needs_the_box_and_emails_the_firm(self):
        case = self.daca_case()
        mail.outbox.clear()
        self.client.post(reverse("portal:account"), {"action": "close", "reason": "Moving"})
        self.assertEqual(self.firm_mail(), [])
        self.client.post(reverse("portal:account"), {"action": "close", "reason": "Moving", "confirm": "on"})
        notice = self.firm_mail()[0]
        self.assertIn("closing", notice.subject.lower())
        self.assertIn("Moving", notice.body)
        case.client.refresh_from_db()
        self.assertTrue(case.client.is_active)                          # nothing deleted automatically

    # -- firm notices -------------------------------------------------------------

    def test_firm_gets_a_branded_email_for_a_new_client(self):
        mail.outbox.clear()
        case = self.daca_case()
        notice = self.firm_mail()[0]
        self.assertIn("New client", notice.subject)
        self.assertIn(f"/staff/case/{case.id}/", notice.alternatives[0][0])

    def test_firm_gets_an_email_when_documents_are_ready_for_review(self):
        case = self.review_case()
        mail.outbox.clear()
        self.submit_documents(case)
        self.assertTrue(any("Ready for review" in m.subject for m in self.firm_mail()))

    def test_get_help_message_reaches_the_firm(self):
        case = self.daca_case()
        mail.outbox.clear()
        self.client.post(reverse("portal:help_message"), {"message": "When is my meeting?", "topic": "appointments"})
        notice = self.firm_mail()[0]
        self.assertIn("When is my meeting?", notice.body)
        self.assertIn(f"/staff/case/{case.id}/", notice.alternatives[0][0])

    def test_new_lead_email_uses_the_branded_layout_with_a_button(self):
        mail.outbox.clear()
        lead = self.finish_quiz("daca-renewal", self.DACA_CLEAN)
        notice = self.firm_mail()[0]
        self.assertIn("New lead", notice.subject)
        self.assertIn(f"/admin/cases/lead/{lead.id}/change/", notice.alternatives[0][0])

    # -- pages ---------------------------------------------------------------------

    def test_study_page_has_topic_icons_and_the_english_test(self):
        call_command("seed_civics")
        case = self.paid_case(Package.objects.get(application_type=self.n400, tier__level=Tier.Level.ENHANCED))
        page = self.client.get(reverse("study:home")).content.decode()
        self.assertIn('class="topic-ico"', page)
        self.assertIn("English test", page)
        self.assertIn("writing_vocab", page)

    def test_filing_packet_button_sits_under_the_card_not_beside_mark_complete(self):
        from pathlib import Path
        from django.conf import settings
        source = (Path(settings.BASE_DIR) / "templates/portal/step_detail.html").read_text()
        after = source.index('class="step-after"')
        submit = source.index('class="doc-submit"')
        packet = source.index("Open my filing packet")
        self.assertTrue(after < packet < submit)


@override_settings(FIRM_NOTIFICATION_EMAIL="firm@example.com")
class Dec9AfternoonTests(NewServicesBase):
    """Dec 9 (afternoon): Help page, client questions, account menu, reminders."""

    def daca_case(self, email="ana@example.com"):
        return self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW), email=email)

    # -- help ------------------------------------------------------------------

    def test_help_page_has_common_questions_and_a_way_to_write_to_us(self):
        self.daca_case()
        page = self.client.get(reverse("portal:help")).content.decode()
        self.assertIn("We're here to help", page)
        self.assertIn("Common questions", page)
        self.assertIn(reverse("portal:help_message"), page)
        self.assertNotIn('class="eyebrow">Help', page)

    @override_settings(ASSISTANT_MODE="clients")
    def test_help_page_and_every_page_offer_the_assistant_when_it_is_on(self):
        self.daca_case()
        self.assertIn(reverse("assistant:ask"), self.client.get(reverse("portal:help")).content.decode())
        self.assertContains(self.client.get(reverse("portal:dashboard")), 'id="fabBtn"')

    @override_settings(ASSISTANT_MODE="staff")
    def test_no_assistant_for_clients_while_it_is_staff_only(self):
        self.daca_case()
        self.assertNotContains(self.client.get(reverse("portal:dashboard")), 'id="fabBtn"')
        self.assertNotContains(self.client.get(reverse("portal:help")), 'name="question"')

    def test_a_question_is_saved_emailed_to_the_firm_and_not_sent_to_monday(self):
        from cases.models import HelpRequest
        case = self.daca_case()
        mail.outbox.clear()
        with mock.patch("cases.monday.push_lead") as push:
            self.client.post(reverse("portal:help_message"), {"topic": "documents", "message": "Is my photo ok?"})
        push.assert_not_called()
        q = HelpRequest.objects.get(case=case)
        self.assertEqual((q.topic, q.message), ("documents", "Is my photo ok?"))
        self.assertTrue(any(m.to == ["firm@example.com"] for m in mail.outbox))

    def test_more_than_three_questions_a_week_points_to_attorney_time(self):
        from cases.models import HelpRequest
        self.daca_case()
        for i in range(4):
            self.client.post(reverse("portal:help_message"), {"message": f"Question {i}"})
        self.assertEqual(HelpRequest.objects.count(), 3)
        self.assertContains(self.client.get(reverse("portal:help_message")), "a few questions this week")

    def test_staff_see_questions_and_a_reply_marks_them_answered(self):
        from cases.models import HelpRequest
        case = self.daca_case()
        self.client.post(reverse("portal:help_message"), {"message": "When do I file?"})
        staff = User.objects.create_superuser("boss@example.com", "boss@example.com", "Str0ng!Pass")
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse("staff:queue")), "When do I file?")
        self.assertContains(self.client.get(reverse("staff:case", args=[case.id])), "Questions from the client")
        self.client.post(reverse("staff:case", args=[case.id]),
                         {"action": "message", "subject": "Filing", "body": "Next week."})
        self.assertIsNotNone(HelpRequest.objects.get(case=case).answered_at)

    def test_assistant_answer_offers_to_send_the_question_to_a_person(self):
        from django.test import override_settings as ov
        case = self.daca_case()
        from assistant.models import Exchange
        Exchange.objects.create(user=case.client, case=case, question="Can I travel?", answer="Ask your attorney.")
        with ov(ASSISTANT_MODE="clients"):
            page = self.client.get(reverse("assistant:ask")).content.decode()
        self.assertIn(reverse("portal:help_message") + "?q=Can%20I%20travel%3F", page)

    # -- account menu and details --------------------------------------------------

    def test_account_lives_in_the_top_menu_not_the_sidebar(self):
        self.daca_case()
        page = self.client.get(reverse("portal:dashboard")).content.decode()
        self.assertIn('id="acctMenu"', page)
        self.assertIn("Log out", page)
        side = page[page.index('<aside class="app-side">'):page.index("</aside>")]
        self.assertNotIn("Account settings", side)
        self.assertNotIn("Add another service", side)

    def test_email_change_password_comes_from_the_pop_up(self):
        case = self.daca_case()
        page = self.client.get(reverse("portal:account")).content.decode()
        self.assertIn('id="pwDialog"', page)
        self.assertNotIn("how we greet you", page)
        r = self.client.post(reverse("portal:account"), {
            "action": "details", "first_name": "Ana", "last_name": "Reyes", "email": "new@example.com",
            "current_password": "wrong"})
        self.assertContains(r, 'data-open="1"')
        case.client.refresh_from_db()
        self.assertEqual(case.client.email, "ana@example.com")

    def test_reminders_can_be_turned_off_in_account_settings(self):
        case = self.daca_case()
        self.client.post(reverse("portal:account"), {
            "action": "details", "first_name": "Ana", "last_name": "Reyes", "email": "ana@example.com"})
        case.client.refresh_from_db()
        self.assertFalse(case.client.wants_reminders)

    # -- reminders -------------------------------------------------------------------

    def quiet_case(self, days=6):
        case = self.daca_case()
        old = timezone.now() - timezone.timedelta(days=days)
        Case.objects.filter(pk=case.pk).update(last_activity_at=old, created_at=old)
        User.objects.filter(pk=case.client.pk).update(last_login=old)
        case.steps.update(completed_at=None)
        case.documents.update(uploaded_at=old)
        return Case.objects.get(pk=case.pk)

    def test_a_reminder_goes_out_after_five_quiet_days(self):
        from cases.reminders import send_due_reminders
        case = self.quiet_case()
        mail.outbox.clear()
        self.assertEqual(send_due_reminders(), 1)
        email = next(m for m in mail.outbox if m.to == ["ana@example.com"])
        self.assertIn("Your next step is waiting", email.subject)
        self.assertIn("/reminders/off/", email.alternatives[0][0])
        self.assertIn("List-Unsubscribe", email.extra_headers)
        case.refresh_from_db()
        self.assertEqual(case.reminders_sent, 1)

    def test_no_reminder_when_active_recently_or_waiting_on_the_firm(self):
        from cases.reminders import send_due_reminders
        case = self.quiet_case(days=2)
        self.assertEqual(send_due_reminders(), 0)
        case = Case.objects.get(pk=case.pk)
        Case.objects.filter(pk=case.pk).update(last_activity_at=timezone.now() - timezone.timedelta(days=9),
                                               status=Case.Status.PENDING_REVIEW)
        User.objects.filter(pk=case.client.pk).update(last_login=timezone.now() - timezone.timedelta(days=9))
        self.assertEqual(send_due_reminders(), 0)

    def test_at_most_weekly_and_three_per_step(self):
        from cases.reminders import send_due_reminders
        self.quiet_case(days=40)
        now = timezone.now()
        self.assertEqual(send_due_reminders(now), 1)
        self.assertEqual(send_due_reminders(now + timezone.timedelta(days=3)), 0)     # too soon
        self.assertEqual(send_due_reminders(now + timezone.timedelta(days=8)), 1)
        self.assertEqual(send_due_reminders(now + timezone.timedelta(days=16)), 1)
        self.assertEqual(send_due_reminders(now + timezone.timedelta(days=24)), 0)    # 3 already

    def test_the_link_in_the_email_turns_reminders_off(self):
        from cases.reminders import send_due_reminders, unsubscribe_token
        case = self.quiet_case()
        url = reverse("reminders_off", args=[unsubscribe_token(case.client)])
        self.client.logout()
        self.assertContains(self.client.get(url), "Turn off reminder emails?")
        case.client.refresh_from_db()
        self.assertTrue(case.client.wants_reminders)                     # opening the link alone does nothing
        self.assertContains(self.client.post(url), "Reminders are off")
        case.client.refresh_from_db()
        self.assertFalse(case.client.wants_reminders)
        self.assertEqual(send_due_reminders(), 0)
        self.assertEqual(self.client.get(reverse("reminders_off", args=["forged"])).status_code, 404)

    def test_send_reminders_command_has_a_dry_run(self):
        from io import StringIO
        self.quiet_case()
        out = StringIO()
        mail.outbox.clear()
        call_command("send_reminders", "--dry-run", stdout=out)
        self.assertIn("1 client would get a reminder", out.getvalue())
        self.assertEqual(mail.outbox, [])


class Dec9EveningTests(NewServicesBase):
    def test_unread_message_has_a_dot_and_a_new_label(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        Message.objects.create(case=case, subject="Hello", body="Hi")
        page = self.client.get(reverse("portal:messages")).content.decode()
        self.assertIn('class="msg-dot"', page)
        self.assertIn('class="msg-pill">New', page)

    def test_client_can_change_a_reported_decision(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        case.steps.update(status="complete")
        self.client.post(reverse("portal:finish"), {"outcome": "denied"})
        self.assertContains(self.client.get(reverse("portal:finish")), "Chose the wrong answer?")
        self.assertContains(self.client.get(reverse("portal:finish") + "?change=1"), 'value="approved"')
        self.client.post(reverse("portal:finish"), {"outcome": "approved"})
        case.refresh_from_db()
        self.assertEqual(case.outcome, "approved")


class AssistantBackgroundTests(NewServicesBase):
    def test_background_lists_booked_meetings_and_only_documents_that_apply(self):
        from assistant.brain import background
        from cases.models import AttorneyMeeting
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.REVIEW))
        AttorneyMeeting.objects.create(case=case, acuity_id="m1",
                                       starts_at=timezone.now() + timezone.timedelta(days=3))
        text = background(case)
        self.assertIn("ATTORNEY MEETINGS:", text)
        self.assertIn("booked, coming up", text)
        self.assertIn("DOCUMENTS STILL NEEDED", text)
        optional = case.application_type.document_categories.filter(is_required=False, is_firm_provided=False) \
            .exclude(id__in=case.applicable_categories.values("id")).first()
        if optional:
            self.assertNotIn(optional.name, text)

    def test_bold_menu_names_are_shown_safely(self):
        from assistant.templatetags.assistant_text import assistant_text
        self.assertEqual(assistant_text("Open **Appointments**\n<b>x</b>"),
                         "Open <strong>Appointments</strong><br>&lt;b&gt;x&lt;/b&gt;")

    @override_settings(ASSISTANT_MODE="clients")
    def test_help_page_links_back_to_past_questions(self):
        from assistant.models import Exchange
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        Exchange.objects.create(user=case.client, case=case, question="Hi?", answer="Hello.")
        resp = self.client.get(reverse("portal:help"))
        self.assertContains(resp, "Go to chat →")
        self.assertNotContains(resp, "past question")


class NavigationAndRepliesTests(NewServicesBase):
    def test_upgrade_from_account_goes_back_to_services_and_payments(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        page = self.client.get(reverse("portal:account") + "?tab=services")
        self.assertContains(page, "?next=upgrade&from=packages")
        hop = self.client.get(reverse("portal:switch_case", args=[case.id]) + "?next=upgrade&from=packages")
        self.assertEqual(hop.url, reverse("portal:upgrade") + "?from=packages")
        self.assertContains(self.client.get(hop.url), "Back to services and payments")

    def test_an_unknown_from_value_is_ignored(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        hop = self.client.get(reverse("portal:switch_case", args=[case.id]) + "?next=upgrade&from=https://evil.example")
        self.assertEqual(hop.url, reverse("portal:upgrade"))
        self.assertContains(self.client.get(reverse("portal:upgrade") + "?from=https://evil.example"), "Back to your case")

    def test_message_page_opened_from_messages_goes_back_there(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        self.assertContains(self.client.get(reverse("portal:help_message") + "?from=messages"), "Back to messages")
        self.assertContains(self.client.get(reverse("portal:help_message")), "Back to help")

    def test_a_reply_shows_as_a_reply_with_the_question(self):
        case = self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        client_user = case.client
        self.client.post(reverse("portal:help_message"), {"message": "When do I file?"})
        staff = User.objects.create_superuser("boss2@example.com", "boss2@example.com", "Str0ng!Pass")
        self.client.force_login(staff)
        self.client.post(reverse("staff:case", args=[case.id]),
                         {"action": "message", "subject": "Filing", "body": "Next week."})
        self.client.force_login(client_user)
        page = self.client.get(reverse("portal:messages"))
        self.assertContains(page, "Reply to your message")
        self.assertContains(page, "When do I file?")

    def test_signup_shows_the_password_checklist(self):
        self.client.logout()
        session = self.client.session
        session["checkout"] = {"package_id": Package.objects.filter(application_type=self.daca).first().id,
                               "acknowledged": True}
        session.save()
        self.assertContains(self.client.get(reverse("accounts:register")), 'id="pwRules"')

    def test_account_page_title_is_clean(self):
        self.paid_case(Package.objects.get(application_type=self.daca, tier__level=Tier.Level.DIY))
        self.assertContains(self.client.get(reverse("portal:account")), "<title>Account settings — LexImmigrate</title>", html=False)


class LegalAndFaqPagesTests(TestCase):
    def test_legal_pages_and_faq_render_with_contents_and_contact(self):
        for name, title in [("legal_terms", "Terms of Service"), ("legal_privacy", "Privacy Policy"),
                            ("legal_notice", "Attorney–Client Notice")]:
            page = self.client.get(reverse(name))
            self.assertContains(page, f"<h1>{title}</h1>", html=False)
            self.assertContains(page, 'id="lgToc"')
            self.assertContains(page, "info@leximmigrate.com")
        faq = self.client.get(reverse("faq"))
        self.assertContains(faq, 'id="faqSearch"')
        self.assertContains(faq, "DACA Renewal")


class EveryPortalPageNeedsLoginTests(TestCase):
    """Guard against a page losing its login check (it happened once)."""

    def test_portal_pages_redirect_anonymous_visitors_to_login(self):
        from django.urls import get_resolver
        names = ["portal:dashboard", "portal:documents", "portal:application", "portal:packet",
                 "portal:packet_zip", "portal:packet_guide", "portal:my_forms", "portal:my_documents",
                 "portal:forms", "portal:appointments", "portal:resources", "portal:messages",
                 "portal:help", "portal:help_message", "portal:finish", "portal:upgrade",
                 "portal:upgrade_done", "portal:account", "accounts:home", "assistant:ask"]
        for name in names:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 302, name)
            self.assertIn("/account/login/", resp["Location"], name)
