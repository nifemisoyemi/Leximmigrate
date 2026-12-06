"""
Load the official civics questions into the study program.

Run with:  python manage.py seed_civics

Reads study/data/civics_2025.json, which was produced from the official USCIS
document "128 Civics Questions and Answers (2025 version)" (form M-1778). The
questions and answers are copied word for word; nothing is written by hand.

Safe to run again: questions are matched by number and updated. One thing is
protected: if an answer was edited in the admin (for example a new Speaker of
the House), running this again does NOT overwrite it, unless you pass
--reset-answers.
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from study.models import CivicsQuestion

DATA = Path(__file__).resolve().parents[2] / "data" / "civics_2025.json"


class Command(BaseCommand):
    help = "Load the official USCIS civics questions (2025 version)."

    def add_arguments(self, parser):
        parser.add_argument("--file", default=str(DATA))
        parser.add_argument("--reset-answers", action="store_true",
                            help="Overwrite answers that were edited in the admin.")

    def handle(self, *args, **options):
        path = Path(options["file"])
        if not path.exists():
            raise CommandError(f"Question file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        edition = data["edition"]
        created = updated = 0
        for row in data["questions"]:
            answers = "\n".join(row["answers"])
            fields = dict(
                section=row["section"], subsection=row.get("subsection", ""),
                text=row["text"], is_65_20=row.get("is_65_20", False),
                answer_changes=row.get("answer_changes", False), note=row.get("note", ""),
                answers_needed=row.get("answers_needed", 1),
            )
            question, was_created = CivicsQuestion.objects.get_or_create(
                edition=edition, number=row["number"], defaults=dict(fields, answers=answers),
            )
            if was_created:
                created += 1
                continue
            for name, value in fields.items():
                setattr(question, name, value)
            if options["reset_answers"] or not question.answer_changes:
                question.answers = answers
            question.save()
            updated += 1
        total = CivicsQuestion.objects.filter(edition=edition).count()
        self.stdout.write(self.style.SUCCESS(
            f"Civics questions ({edition}): {created} added, {updated} updated, {total} total."))
