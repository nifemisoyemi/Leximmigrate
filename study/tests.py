"""Tests for the study program. The questions here are made-up test data;
the real ones are loaded from the official USCIS list by seed_civics."""

import json
import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from cases.models import Case, Payment
from catalog.models import Package, Tier
from checkout.views import _fulfill
from study import rules
from study.models import CardProgress, CivicsQuestion, PracticeTest


def make_questions(count=30):
    for n in range(1, count + 1):
        CivicsQuestion.objects.create(
            edition=rules.EDITION, number=n,
            section="American Government" if n <= count // 2 else "American History",
            text=f"Test question {n}?", answers=f"Answer {n}a\nAnswer {n}b",
            is_65_20=(n % 2 == 0),
        )


class StudyBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_catalog", verbosity=0)
        call_command("seed_document_categories", verbosity=0)
        make_questions()

    def client_with(self, level, email="stu@example.com"):
        user = User.objects.create_user(username=email, email=email, password="Str0ng!Pass",
                                        first_name="Stu", last_name="Dent")
        package = Package.objects.get(application_type__code="N-400", tier__level=level)
        payment = Payment.objects.create(user=user, package=package,
                                         amount_cents=package.price_cents,
                                         stripe_checkout_session_id=f"cs_{email}")
        _fulfill({"id": payment.stripe_checkout_session_id, "payment_status": "paid",
                  "payment_intent": "pi"})
        self.client.force_login(user)
        return user


class AccessTests(StudyBase):
    def test_enhanced_clients_get_the_study_program(self):
        self.client_with(Tier.Level.ENHANCED)
        page = self.client.get(reverse("study:home"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "0 of 30")
        self.assertContains(self.client.get(reverse("portal:resources")),
                            "Your study program: flashcards and practice tests")

    def test_lower_packages_are_sent_to_study_resources_with_an_upgrade_link(self):
        self.client_with(Tier.Level.REVIEW)
        for name in ("study:home", "study:cards"):
            self.assertRedirects(self.client.get(reverse(name)), reverse("portal:resources"))
        page = self.client.get(reverse("portal:resources"))
        self.assertContains(page, "Included with the Enhanced and Full Service packages")
        self.assertContains(page, "See upgrade options")
        self.assertContains(page, "128 civics questions")      # official links stay open

    def test_logged_out_visitors_are_sent_to_log_in(self):
        self.assertEqual(self.client.get(reverse("study:home")).status_code, 302)


class FlashcardTests(StudyBase):
    def test_marking_cards_updates_progress(self):
        user = self.client_with(Tier.Level.ENHANCED)
        q1, q2 = CivicsQuestion.objects.order_by("number")[:2]
        self.client.post(reverse("study:mark"), {"question": q1.id, "right": "yes"})
        self.client.post(reverse("study:mark"), {"question": q2.id, "right": "no"})
        self.assertEqual(CardProgress.objects.get(user=user, question=q1).status, "known")
        self.assertEqual(CardProgress.objects.get(user=user, question=q2).status, "learning")
        home = self.client.get(reverse("study:home"))
        self.assertContains(home, "1 of 30")
        self.assertContains(home, "Review the ones I missed")
        # A card can move from "learning" to "known".
        self.client.post(reverse("study:mark"), {"question": q2.id, "right": "yes"})
        self.assertEqual(CardProgress.objects.get(user=user, question=q2).status, "known")

    def test_deck_filters(self):
        user = self.client_with(Tier.Level.ENHANCED)
        q = CivicsQuestion.objects.get(number=3)
        CardProgress.objects.create(user=user, question=q, status="learning")
        page = self.client.get(reverse("study:cards") + "?only=learning")
        self.assertEqual([c["number"] for c in page.context["deck"]], [3])
        page = self.client.get(reverse("study:cards") + "?section=American History")
        self.assertEqual(len(page.context["deck"]), 15)
        page = self.client.get(reverse("study:cards") + "?only=starred")
        self.assertTrue(all(c["number"] % 2 == 0 for c in page.context["deck"]))

    def test_known_cards_go_to_the_back_of_the_deck(self):
        user = self.client_with(Tier.Level.ENHANCED)
        CardProgress.objects.create(user=user, question=CivicsQuestion.objects.get(number=1),
                                    status="known")
        deck = self.client.get(reverse("study:cards")).context["deck"]
        self.assertEqual(deck[0]["number"], 2)
        self.assertEqual(deck[-1]["number"], 1)


class PracticeTestTests(StudyBase):
    def take(self, right_count, short=False):
        self.client.post(reverse("study:test_start"), {"version": "short"} if short else {})
        test = PracticeTest.objects.latest("started_at")
        for i in range(test.total):
            page = self.client.get(reverse("study:test", args=[test.id]))
            question = page.context["question"]
            self.client.post(reverse("study:test", args=[test.id]),
                             {"question": question.id, "right": "yes" if i < right_count else "no"})
        test.refresh_from_db()
        return test

    def test_a_test_asks_20_and_passes_at_12(self):
        self.client_with(Tier.Level.FULL_SERVICE)
        test = self.take(12)
        self.assertEqual((test.total, test.score, test.pass_mark), (20, 12, 12))
        self.assertTrue(test.passed)
        self.assertIsNotNone(test.finished_at)
        self.assertEqual(len(set(test.question_ids)), 20)
        result = self.client.get(reverse("study:result", args=[test.id]))
        self.assertContains(result, "You passed")
        self.assertEqual(len(result.context["missed"]), 8)

    def test_eleven_right_is_not_a_pass_and_missed_cards_are_saved(self):
        user = self.client_with(Tier.Level.ENHANCED)
        test = self.take(11)
        self.assertFalse(test.passed)
        self.assertContains(self.client.get(reverse("study:result", args=[test.id])), "Not yet")
        self.assertEqual(CardProgress.objects.filter(user=user, status="learning").count(), 9)

    def test_the_shorter_test_asks_10_starred_questions_and_passes_at_6(self):
        self.client_with(Tier.Level.ENHANCED)
        test = self.take(6, short=True)
        self.assertEqual((test.total, test.pass_mark, test.passed), (10, 6, True))
        self.assertTrue(all(q.is_65_20 for q in
                            CivicsQuestion.objects.filter(id__in=test.question_ids)))

    def test_an_answer_for_the_wrong_question_is_ignored(self):
        self.client_with(Tier.Level.ENHANCED)
        self.client.post(reverse("study:test_start"))
        test = PracticeTest.objects.latest("started_at")
        self.client.post(reverse("study:test", args=[test.id]), {"question": 999999, "right": "yes"})
        test.refresh_from_db()
        self.assertEqual(test.answered, 0)

    def test_one_client_cannot_open_another_clients_test(self):
        self.client_with(Tier.Level.ENHANCED)
        self.client.post(reverse("study:test_start"))
        test = PracticeTest.objects.latest("started_at")
        self.client_with(Tier.Level.ENHANCED, email="other@example.com")
        self.assertEqual(self.client.get(reverse("study:test", args=[test.id])).status_code, 404)


class SeedTests(TestCase):
    def write(self, questions):
        path = Path(tempfile.mkdtemp()) / "civics.json"
        path.write_text(json.dumps({"edition": "2025", "questions": questions}))
        return str(path)

    def test_seed_loads_and_keeps_admin_edits_to_changing_answers(self):
        rows = [
            {"number": 1, "section": "American Government", "text": "Q one?",
             "answers": ["A", "B"]},
            {"number": 2, "section": "American Government", "text": "Who is X now?",
             "answers": ["Old Name"], "answer_changes": True, "is_65_20": True},
        ]
        path = self.write(rows)
        call_command("seed_civics", file=path, verbosity=0)
        self.assertEqual(CivicsQuestion.objects.count(), 2)
        self.assertEqual(CivicsQuestion.objects.get(number=1).answer_list, ["A", "B"])
        changing = CivicsQuestion.objects.get(number=2)
        changing.answers = "New Name"
        changing.save()
        call_command("seed_civics", file=path, verbosity=0)
        self.assertEqual(CivicsQuestion.objects.count(), 2)
        self.assertEqual(CivicsQuestion.objects.get(number=2).answers, "New Name")
        call_command("seed_civics", file=path, reset_answers=True, verbosity=0)
        self.assertEqual(CivicsQuestion.objects.get(number=2).answers, "Old Name")


class OfficialQuestionFileTests(TestCase):
    """The shipped data file: the official USCIS list, loaded as is."""

    @classmethod
    def setUpTestData(cls):
        call_command("seed_civics", verbosity=0)

    def test_all_128_questions_load_with_20_starred(self):
        questions = CivicsQuestion.objects.filter(edition="2025")
        self.assertEqual(questions.count(), 128)
        self.assertEqual(list(questions.values_list("number", flat=True)), list(range(1, 129)))
        self.assertEqual(questions.filter(is_65_20=True).count(), 20)
        self.assertEqual(sum(len(q.answer_list) for q in questions), 410)
        self.assertFalse([q.number for q in questions if not q.answer_list])

    def test_spot_checks_against_the_official_wording(self):
        q1 = CivicsQuestion.objects.get(number=1)
        self.assertEqual(q1.text, "What is the form of government of the United States?")
        self.assertEqual(q1.answer_list, ["Republic", "Constitution-based federal republic",
                                          "Representative democracy"])
        q7 = CivicsQuestion.objects.get(number=7)
        self.assertEqual((q7.answer_list, q7.is_65_20), (["Twenty-seven (27)"], True))
        q81 = CivicsQuestion.objects.get(number=81)
        self.assertEqual((q81.answers_needed, len(q81.answer_list)), (5, 13))
        self.assertEqual(q81.answers_label, "Give 5 of these")
        self.assertTrue(CivicsQuestion.objects.get(number=38).answer_changes)

    def test_topics_and_test_sizes(self):
        topics = {q.group for q in CivicsQuestion.objects.all()}
        self.assertEqual(len(topics), 8)
        self.assertIn("System of Government", topics)
        self.assertEqual((rules.ASKED, rules.PASS_MARK, rules.ASKED_SHORT, rules.PASS_MARK_SHORT),
                         (20, 12, 10, 6))


class EnglishPracticeTests(TestCase):
    """English practice sentences only use words from the official lists."""

    def test_every_practice_sentence_uses_only_official_vocabulary(self):
        from study import english
        for read, write in english.PAIRS:
            for w in english.words(read):
                self.assertIn(w, english.READING_WORDS, f"{w!r} in reading sentence {read!r}")
            for w in english.words(write):
                self.assertIn(w, english.WRITING_WORDS, f"{w!r} in writing sentence {write!r}")

    def test_there_are_enough_sentences_for_a_practice_test(self):
        from study import english
        self.assertGreaterEqual(len(english.PAIRS), 6)
        self.assertGreaterEqual(len(english.SPEAKING), 10)


class EnglishPracticePageTests(StudyBase):
    def test_enhanced_clients_get_the_english_practice_page(self):
        self.client_with(Tier.Level.ENHANCED)
        page = self.client.get(reverse("study:english") + "?tab=writing")
        self.assertEqual(page.status_code, 200)
        for text in ("Practice the English test", "Reading", "Writing", "Speaking", "Practice test",
                     "Washington was the first President."):
            self.assertContains(page, text)
        self.assertContains(self.client.get(reverse("study:home")), reverse("study:english"))

    def test_lower_packages_are_sent_to_study_resources(self):
        self.client_with(Tier.Level.REVIEW)
        self.assertRedirects(self.client.get(reverse("study:english")), reverse("portal:resources"))
