"""
study: the citizenship study program (flashcards and practice tests).

The civics questions are DATA, loaded from the official USCIS list by
`python manage.py seed_civics`. Nothing here invents a question or an answer.

The civics test is spoken: an officer asks a question and the applicant
answers out loud. So practice here works the same way. The client reads the
question, answers in their head or out loud, reveals the accepted answers,
and marks whether they got it. There are no multiple-choice options, because
the real test has none.
"""

from django.conf import settings
from django.db import models


class CivicsQuestion(models.Model):
    """One question from the official USCIS civics list."""
    edition = models.CharField(max_length=20, default="2025")
    number = models.PositiveIntegerField()
    section = models.CharField(max_length=120)                 # "American Government"
    subsection = models.CharField(max_length=160, blank=True)  # "A: Principles of American Government"
    text = models.TextField()
    # Every accepted answer, one per line, exactly as USCIS lists them.
    answers = models.TextField()
    # Marked with an asterisk by USCIS: the shorter list for applicants who are
    # 65 or older and have been permanent residents for 20 years or more.
    is_65_20 = models.BooleanField(default=False)
    # The answer depends on where the client lives or on who holds an office
    # today (their senator, the governor, the President...). Shown with a
    # reminder to check the current answer.
    answer_changes = models.BooleanField(default=False)
    # Some questions ask for more than one item ("Name five of the 13 states").
    answers_needed = models.PositiveIntegerField(default=1)
    note = models.TextField(blank=True)

    class Meta:
        ordering = ["edition", "number"]
        constraints = [
            models.UniqueConstraint(fields=["edition", "number"], name="unique_civics_question")
        ]

    @property
    def answer_list(self):
        return [line.strip() for line in self.answers.splitlines() if line.strip()]

    @property
    def group(self):
        """The topic this question is studied under."""
        return self.subsection or self.section

    @property
    def answers_label(self):
        if self.answers_needed > 1:
            return f"Give {self.answers_needed} of these"
        if len(self.answer_list) > 1:
            return "Any one of these is correct"
        return "The answer"

    def __str__(self):
        return f"{self.number}. {self.text[:60]}"


class CardProgress(models.Model):
    """How one client is doing on one question."""
    class Status(models.TextChoices):
        LEARNING = "learning", "Still learning"
        KNOWN = "known", "I know this"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="card_progress")
    question = models.ForeignKey(CivicsQuestion, on_delete=models.CASCADE, related_name="progress")
    status = models.CharField(max_length=10, choices=Status.choices)
    times_seen = models.PositiveIntegerField(default=0)
    times_right = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "question"], name="unique_card_progress")
        ]


class PracticeTest(models.Model):
    """One practice test: a random set of questions, self-marked."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="practice_tests")
    question_ids = models.JSONField(default=list)      # in the order asked
    results = models.JSONField(default=dict)           # {"question id": true/false}
    pass_mark = models.PositiveIntegerField()
    short_version = models.BooleanField(default=False)  # the 65/20 version
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at"]

    @property
    def total(self):
        return len(self.question_ids)

    @property
    def answered(self):
        return len(self.results)

    @property
    def score(self):
        return sum(1 for right in self.results.values() if right)

    @property
    def passed(self):
        return self.score >= self.pass_mark
