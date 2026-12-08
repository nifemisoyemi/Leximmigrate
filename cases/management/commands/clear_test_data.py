"""
Delete all TEST client data, for the staging server before real testers start.

    python manage.py clear_test_data          # shows what WOULD be deleted, changes nothing
    python manage.py clear_test_data --yes    # actually deletes it

Deletes: every case (with its steps, documents and their files, messages,
notes), every payment record, every lead (quiz result), assistant
conversations, study progress, and every account that is NOT staff.

Keeps: staff and superuser accounts, and all site content (services,
packages, steps, forms, quiz questions, civics questions).

Safety: refuses to run unless the server's .env has
    ALLOW_TEST_DATA_RESET=true
Never set that on the production server.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from accounts.models import User
from cases.models import Case, Document, Lead, Payment


class Command(BaseCommand):
    help = "Delete all test clients, cases, payments and leads (staging only)."

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Really delete.")

    def handle(self, *args, **options):
        if not getattr(settings, "ALLOW_TEST_DATA_RESET", False):
            raise CommandError("Refused: this server is not marked as a test server. "
                               "Add ALLOW_TEST_DATA_RESET=true to .env first (never on production).")
        clients = User.objects.filter(is_staff=False, is_superuser=False)
        counts = {
            "client accounts": clients.count(),
            "cases": Case.objects.count(),
            "uploaded documents": Document.objects.count(),
            "payments": Payment.objects.count(),
            "leads (quiz results)": Lead.objects.count(),
        }
        for name, number in counts.items():
            self.stdout.write(f"  {number:>5}  {name}")
        kept = User.objects.exclude(id__in=clients.values("id"))
        self.stdout.write("Kept accounts: " + (", ".join(sorted(u.email or u.username for u in kept))
                                               or "none"))
        if not options["yes"]:
            self.stdout.write(self.style.WARNING("Nothing deleted. Run again with --yes to delete the above."))
            return

        files = [d.file for d in Document.objects.exclude(file="")]
        with transaction.atomic():
            Payment.objects.all().delete()          # payments protect cases and users
            Case.objects.all().delete()             # steps, documents, messages go with them
            Lead.objects.all().delete()
            clients.delete()                        # assistant + study records go with them
        removed = 0
        for f in files:
            try:
                f.storage.delete(f.name)
                removed += 1
            except Exception:
                pass
        self.stdout.write(self.style.SUCCESS(f"Deleted. {removed} uploaded file(s) removed from storage."))
