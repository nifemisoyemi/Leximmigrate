"""
Seed the portal's Forms library for the N-400 (naturalization) application.

Run with:  python manage.py seed_official_forms

Each row is one official USCIS form, described in plain English for clients
who are not lawyers. Links point to the form's official USCIS page (never a
copy we host), because USCIS replaces form editions and rejects old ones.

Deliberately NOT stored here: filing fees and edition dates. They change, and
a wrong number on our site is worse than sending the client to the source.

Idempotent via update_or_create on (application_type, code): safe to re-run;
edits made here win over admin edits for these rows.
"""

from django.core.management.base import BaseCommand

from catalog.models import ApplicationType, OfficialForm

G = OfficialForm.Group

FORMS = [
    # (order, group, code, name, summary, who_needs, tip, url, pdf_url)
    # url = the form's page on uscis.gov; pdf_url = the blank form itself.
    (1, G.MAIN, "N-400", "Application for Naturalization",
     "This is your citizenship application. It asks about you, your family, "
     "your work, your trips outside the U.S., and your history.",
     "Everyone applying for citizenship.",
     "You can fill it out online in a free USCIS account, or print it and mail "
     "it. If you are asking for a fee waiver or a reduced fee, you must file "
     "on paper by mail. Asking for a reduced fee is Part 10 of the N-400 "
     "itself, so there is no separate form for it.",
     "https://www.uscis.gov/n-400",
     "https://www.uscis.gov/sites/default/files/document/forms/n-400.pdf"),

    (2, G.SITUATIONAL, "I-912", "Request for Fee Waiver",
     "Asks USCIS to let you apply without paying the filing fee.",
     "Only people who cannot afford the fee, for example because of low "
     "income or because they receive certain public benefits.",
     "It must be mailed together with a paper N-400. It cannot be filed "
     "online, and it cannot be sent later on its own. Remember to sign it.",
     "https://www.uscis.gov/i-912",
     "https://www.uscis.gov/sites/default/files/document/forms/i-912.pdf"),

    (3, G.SITUATIONAL, "N-648", "Medical Certification for Disability Exceptions",
     "Asks USCIS to excuse you from the English test, the civics test, or "
     "both, because of a physical or developmental disability or a mental "
     "impairment.",
     "Only people asking for that exception. A medical professional fills it "
     "out for you. You do not fill it out yourself.",
     "Send it in with your N-400. The medical professional must sign it "
     "within the 6 months before you file.",
     "https://www.uscis.gov/n-648",
     "https://www.uscis.gov/sites/default/files/document/forms/n-648.pdf"),

    (4, G.SITUATIONAL, "N-426", "Request for Certification of Military or Naval Service",
     "Asks the military to confirm your service record for USCIS.",
     "Only people applying for citizenship based on U.S. military service.",
     "If you are serving now, your commanding officer must certify it. A "
     "recruiter cannot. If you have left the military, a copy of your DD-214 "
     "may be enough. The form's page explains when.",
     "https://www.uscis.gov/n-426",
     "https://www.uscis.gov/sites/default/files/document/forms/n-426.pdf"),

    (5, G.PAPER, "G-1450", "Authorization for Credit Card Transactions",
     "Lets you pay the filing fee by credit card when you mail your "
     "application.",
     "Only people filing on paper who want to pay by card. The card must be "
     "from a U.S. bank.",
     "Put it on top of your application. If you file online, you pay inside "
     "your USCIS account and do not need this form.",
     "https://www.uscis.gov/g-1450",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1450.pdf"),

    (6, G.PAPER, "G-1650", "Authorization for ACH Transactions",
     "Lets you pay the filing fee straight from a U.S. bank account when you "
     "mail your application.",
     "Only people filing on paper who want to pay from their bank account "
     "instead of a card.",
     "If you file online, you pay inside your USCIS account and do not need "
     "this form.",
     "https://www.uscis.gov/g-1650",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1650.pdf"),

    (7, G.PAPER, "G-1145", "e-Notification of Application/Petition Acceptance",
     "Asks USCIS to send you a text message or email when they receive your "
     "mailed application.",
     "Optional. Helpful for anyone filing on paper who wants to know the "
     "application arrived.",
     "Clip it to the front of the first page of your application.",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf"),

    (8, G.AFTER, "AR-11", "Change of Address",
     "Tells USCIS your new address after you move.",
     "Anyone who moves while their application is waiting.",
     "Do this as soon as you move. USCIS mails your interview and oath "
     "ceremony notices, and a missed notice can get your application denied. "
     "The fastest way is to change your address online.",
     "https://www.uscis.gov/addresschange",
     ""),

    (9, G.AFTER, "N-336", "Request for a Hearing on a Decision in Naturalization Proceedings",
     "If USCIS denies your application and you believe that was a mistake, "
     "this asks for a hearing with an immigration officer to look at it again.",
     "Only people whose N-400 was denied.",
     "There is a deadline. It is printed on your denial letter. Talking to an "
     "attorney before you file this is a good idea.",
     "https://www.uscis.gov/n-336",
     "https://www.uscis.gov/sites/default/files/document/forms/n-336.pdf"),
]


class Command(BaseCommand):
    help = "Seed the Forms library (official USCIS forms) for the N-400 application."

    def handle(self, *args, **options):
        app = ApplicationType.objects.filter(code="N-400").first()
        if not app:
            self.stderr.write("N-400 application type not found — run seed_catalog first.")
            return

        for order, group, code, name, summary, who_needs, tip, url, pdf_url in FORMS:
            obj, created = OfficialForm.objects.update_or_create(
                application_type=app, code=code,
                defaults=dict(order=order, group=group, name=name, summary=summary,
                              who_needs=who_needs, tip=tip, url=url, pdf_url=pdf_url),
            )
            self.stdout.write(("Created " if created else "Updated ") + f"{order}. {code}")

        self.stdout.write(self.style.SUCCESS(f"Seeded {len(FORMS)} official forms."))
