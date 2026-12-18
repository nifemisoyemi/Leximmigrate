"""Check what Acuity sends back for one client, and whether each booking
counts as a meeting. Prints no keys.

    python manage.py acuity_check client@example.com
"""

from django.conf import settings
from django.core.cache import cache
from django.core.management.base import BaseCommand

from cases import acuity
from cases.models import Case


class Command(BaseCommand):
    help = "Show a client's Acuity bookings and how the portal counts them."

    def add_arguments(self, parser):
        parser.add_argument("email")

    def handle(self, email, **options):
        out = self.stdout.write
        if not acuity.configured():
            out("Acuity keys are not set (ACUITY_USER_ID and ACUITY_API_KEY in .env).")
            return
        cache.delete(f"acuity:all:{email.lower()}")
        import requests
        try:
            status = requests.get(acuity.API_URL, params={"max": 1},
                                  auth=(str(settings.ACUITY_USER_ID), settings.ACUITY_API_KEY), timeout=6).status_code
        except Exception:
            status = None
        if status == 401:
            out("Acuity says the User ID or API key is wrong (401). Copy them again from Acuity → Integrations → API.")
            return
        if status == 403:
            out("Acuity refused (403). The keys are right, but Acuity only allows its API on the Premium plan.")
            return
        rows = acuity._fetch_all(email)
        if rows is None:
            out("Could not reach Acuity. Check the keys in .env (no spaces after =) and your internet.")
            return
        out(f"Acuity returned {len(rows)} booking(s) for {email}.")
        types = settings.ACUITY_MEETING_TYPE_IDS or "(not set: every type counts)"
        out(f"ACUITY_MEETING_TYPE_IDS: {types}")
        cases = list(Case.objects.filter(client__email__iexact=email).select_related("application_type", "package__tier"))
        for c in cases:
            out(f"Service: {c.application_type.display_name}, bought {c.created_at:%Y-%m-%d %H:%M}, "
                f"includes {c.package.tier.included_meetings} meeting(s)")
        for r in rows:
            counts = acuity._counts_as_meeting(r)
            out(f"- id {r.get('id')}: {r.get('datetime')} | type {r.get('appointmentTypeID')} "
                f"({r.get('type')}) | booked {r.get('datetimeCreated') or 'unknown'} | "
                f"{'counts' if counts else 'not an attorney meeting type'}")
        for c in cases:
            mt = acuity.meeting_summary(c)
            out(f"{c.application_type.display_name}: {mt['used']} booked, {mt['remaining']} left")
