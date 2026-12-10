from django.core.management.base import BaseCommand

from cases.reminders import send_due_reminders


class Command(BaseCommand):
    help = "Email clients whose next step has been waiting a while (run once a day)."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true",
                            help="Only count who would get a reminder; send nothing.")

    def handle(self, *args, **options):
        count = send_due_reminders(dry_run=options["dry_run"])
        verb = "would get" if options["dry_run"] else "got"
        self.stdout.write(f"{count} client{'s' if count != 1 else ''} {verb} a reminder.")
