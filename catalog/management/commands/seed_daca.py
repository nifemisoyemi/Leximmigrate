"""
Seed EVERYTHING for DACA renewal (Forms I-821D, I-765 and I-765WS).

Run with:  python manage.py seed_daca
Requires:  python manage.py seed_catalog   (creates the shared tiers first)

RENEWALS ONLY. First-time (initial) DACA requests are accepted by USCIS but
cannot be approved under a court order, so this service does not sell them:
the eligibility questions stop those visitors and explain why.

PRICES (set by the firm, December 2026):
    regular:       DIY $199, Attorney Review $695, Full Service $1,499
    introductory:  DIY $150, Attorney Review $375, Full Service $750
The client is charged the introductory price; the regular price is shown
crossed out. To end the promotion, set each package's Price to its regular
price in the admin and clear "Regular price cents". Prices exclude government
filing fees. Attorney Review is marked as the recommended package.

Prices are only written when a package is first created. To force the prices
in this file onto an existing database:  python manage.py seed_daca --set-prices

Idempotent: safe to run repeatedly.
"""

from django.core.management.base import BaseCommand

from catalog.models import OfficialForm, Tier
from catalog.seeding import (
    QuestionBuilder, add_price_argument, paper_and_after_forms, seed_application,
)

CODE = "DACA"

APPLICATION = dict(
    name="DACA Renewal", order=4, is_active=True,
    description="Renewal of Deferred Action for Childhood Arrivals and its work permit.",
    slug="daca-renewal",
    public_name="DACA Renewal",
    headline="Renew my DACA",
    summary="Renew your DACA and your work permit together, with a clear guide "
            "and as much attorney help as you choose.",
    who_for="You have DACA now, or it expired less than 1 year ago\n"
            "Your DACA and work permit expire in the next 5 months\n"
            "You want to renew on time, so there is no gap in your work permit",
    journey_label="DACA renewal",
    main_form_code="I-821D",
    main_form_name="Consideration of Deferred Action for Childhood Arrivals",
    not_eligible_heading="This isn't the right service for you",
    result_tip="USCIS recommends sending your renewal 120 to 150 days (about 4 to 5 "
               "months) before your current DACA expires.",
    has_study_resources=False,
)

COMMON_FEATURES = (
    "Step-by-step guide to renewing your DACA and work permit\n"
    "All three official forms, explained in plain English\n"
    "A document checklist built for your situation\n"
    "A filing packet with clear how-to-file instructions\n"
)
# level -> (charged price, regular price, recommended?, tagline, features)
PACKAGES = {
    Tier.Level.DIY: (
        15000, 19900, False, "You prepare and file it yourself, with a clear guide",
        COMMON_FEATURES + "You prepare and file everything yourself",
    ),
    Tier.Level.REVIEW: (
        37500, 69500, True, "A licensed attorney checks everything before you file",
        COMMON_FEATURES +
        "A licensed attorney reviews your forms and documents before you file\n"
        "1 one-on-one attorney meeting (up to 1 hour)",
    ),
    Tier.Level.FULL_SERVICE: (
        75000, 149900, False, "Your attorney prepares and files it for you",
        "Your attorney prepares all three forms for you\n"
        "Your attorney files your renewal with USCIS on your behalf\n"
        "A document checklist built for your situation\n"
        "A copy of everything that was filed, for your records",
    ),
}

STEPS = [
    (1, "Introduction",
     "Here's what happens, in order, so nothing catches you by surprise.",
     False, False, False, False, False,
     "Renewing DACA is a short process with clear stages. Here is the whole "
     "thing, so you always know where you are:\n\n"
     "1. <strong>Fill out your forms</strong>. There are three, and they are filed "
     "together.\n"
     "2. <strong>Gather your documents</strong>. Most people only need a few.\n"
     "3. <strong>File</strong> your renewal with USCIS, the government agency "
     "that handles DACA.\n"
     "4. <strong>Track your case</strong> while USCIS works on it.\n"
     "5. <strong>Receive your approval</strong> and your new work permit in the mail.\n\n"
     "<strong>Timing matters.</strong> USCIS recommends filing 120 to 150 days "
     "(about 4 to 5 months) before your current DACA expires."
     "{% if case.package.tier.includes_representation %}"
     "\n\nWith your package, your attorney prepares and files your renewal for "
     "you. Your part is to give us your information and documents."
     "{% elif case.package.tier.includes_document_review %}"
     "\n\nWith your package, a licensed attorney reviews your forms and "
     "documents before you file."
     "{% else %}"
     "\n\nYou are doing this yourself, and this guide walks you through every step."
     "{% endif %}",
     [("About DACA renewals (USCIS)", "https://www.uscis.gov/DACA")]),

    (2, "Fill out your forms",
     "Complete the three forms that make up a DACA renewal.",
     False, True, False, False, True,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney prepares your forms for you. You do not need to fill them "
     "out yourself. If you have already started any of them, you can upload "
     "them below so your attorney can use them."
     "{% else %}"
     "A DACA renewal is three forms, sent together:\n\n"
     "- <strong>Form I-821D</strong> asks to renew your DACA.\n"
     "- <strong>Form I-765</strong> asks for your new work permit.\n"
     "- <strong>Form I-765WS</strong> is a one-page worksheet about your income "
     "and expenses.\n\n"
     "For each one: <strong>download</strong> it below, <strong>fill it out "
     "completely</strong>, and <strong>upload it here</strong>. Do not send "
     "anything to the government yet. You do that later, at the File step.\n\n"
     "On Form I-821D, choose <strong>Renewal Request</strong>. Your name, date of "
     "birth, and A-Number should match your last DACA approval notice."
     "{% endif %}",
     []),

    (3, "Gather your documents",
     "Upload the few documents that go with your renewal.",
     True, False, False, False, False, "", []),

    (4, "Meet with your attorney",
     "Go over your forms and documents together before filing.",
     False, False, False, True, False,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney will go over your situation with you and confirm everything "
     "needed to prepare and file your renewal. Book a time below."
     "{% else %}"
     "Your package includes a one-on-one meeting with a licensed attorney "
     "({{ meetings_note }}). Use it to ask questions and to go over your "
     "renewal before you file. Book a time below."
     "{% endif %}",
     []),

    (5, "File your renewal",
     "Send your renewal to USCIS.",
     False, True, True, False, False,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney files your renewal with USCIS for you. You do not need to "
     "send anything yourself. This step is marked complete once it has been filed."
     "{% else %}"
     "<strong>You're ready to file.</strong> Everything you prepared is in your "
     "<strong>Filing packet</strong>, in the menu on the left.\n\n"
     "1. Open your Filing packet and choose <strong>How to file</strong>. It walks "
     "you through every step, including how to create your free USCIS account.\n"
     "2. File your renewal.\n"
     "3. Come back here and mark this step complete.\n\n"
     "The government's filing fee is paid directly to USCIS. It is separate "
     "from what you paid LexImmigrate."
     "{% endif %}",
     [("Check the current filing fee", "https://www.uscis.gov/forms/filing-fees")]),

    (6, "Track your case",
     "Keep your receipt notice and watch for updates from USCIS.",
     False, False, False, False, False,
     "After you file, USCIS sends you a <strong>receipt notice</strong>. It has "
     "your receipt number: 3 letters followed by 10 numbers. Keep this notice "
     "somewhere safe.\n\n"
     "<strong>Your current work permit is not extended while you wait.</strong> "
     "It is valid only until the date printed on it. This is why filing early "
     "matters.\n\n"
     "<strong>USCIS may schedule a fingerprint appointment.</strong> They call it "
     "a biometrics appointment. If you get a notice for one, bring the notice and "
     "a photo ID.\n\n"
     "<strong>If you move,</strong> tell USCIS right away so your notices and "
     "new card go to the right address.",
     [("Check your case status", "https://egov.uscis.gov/"),
      ("See typical wait times", "https://egov.uscis.gov/processing-times/"),
      ("Change your address with USCIS", "https://www.uscis.gov/addresschange")]),

    (7, "Receive your approval",
     "Your approval notice and new work permit arrive by mail.",
     False, False, False, False, False,
     "When USCIS approves your renewal, you get an <strong>approval notice</strong> "
     "and a new <strong>work permit</strong> card in the mail.\n\n"
     "When they arrive:\n\n"
     "- <strong>Check every detail</strong>: your name, date of birth, and the "
     "dates on the card. If something is wrong, reach out through Get Help.\n"
     "- <strong>Give your employer</strong> the new card so they can update "
     "their records.\n"
     "- <strong>Write down the new expiration date</strong>, and plan to renew "
     "again 4 to 5 months before it.\n"
     "- <strong>Keep the approval notice.</strong> You will need it for your "
     "next renewal.\n\n"
     "If a long time passes, or USCIS asks you for more information, "
     "{% if case.package.tier.includes_representation %}"
     "your attorney will handle it."
     "{% else %}"
     "reach out through <strong>Get Help</strong> and a real person will help "
     "you understand what to do next."
     "{% endif %}",
     [("Check your case status", "https://egov.uscis.gov/")]),
]

CATEGORIES = [
    (1, "Your current work permit", True, True,
     "A copy of both sides of your work permit card (USCIS calls it an "
     "Employment Authorization Document, or EAD).",
     False, "", ""),
    (2, "Your last DACA approval notice", True, True,
     "The approval notice USCIS mailed you the last time your DACA was "
     "approved. It is called Form I-797.",
     False, "", ""),
    (3, "A passport-style photo", True, True,
     "A recent color photo of you, 2 by 2 inches, with a white background, "
     "like a passport photo. If you file by mail you send two printed copies.",
     False, "", ""),
    (4, "Court or police records", False, True,
     "Only if you were arrested, charged, or convicted since your last DACA "
     "approval: the records for each case, including how it ended.",
     False, "", ""),
    (5, "Travel permission documents", False, True,
     "Only if you traveled outside the U.S. since your last DACA approval: "
     "your advance parole document and proof of the dates you left and returned.",
     False, "", ""),

    # --- Forms (shown on the Forms step, not the Documents page) -------------
    (10, "Completed Form I-821D (your DACA renewal request)", True, False,
     "Fill it out completely, choose Renewal Request, save it as a PDF, and "
     "upload it here. Do not send it to the government yet.",
     True, "https://www.uscis.gov/i-821d", "I-821D"),
    (11, "Completed Form I-765 (your work permit application)", True, False,
     "Fill it out completely, save it as a PDF, and upload it here. It is "
     "sent together with Form I-821D.",
     True, "https://www.uscis.gov/i-765", "I-765"),
    (12, "Completed Form I-765WS (the worksheet)", True, False,
     "A one-page worksheet about your yearly income, expenses, and what you "
     "own. Fill it out, save it as a PDF, and upload it here.",
     True, "https://www.uscis.gov/i-765", "I-765WS"),
]

G = OfficialForm.Group
FORMS = [
    (1, G.MAIN, "I-821D", "Consideration of Deferred Action for Childhood Arrivals",
     "This is the request to renew your DACA. It asks who you are and what has "
     "changed since your last approval.",
     "Everyone renewing DACA.",
     "Choose “Renewal Request”. It must be sent together with Form I-765 and "
     "the I-765 worksheet.",
     "https://www.uscis.gov/i-821d",
     "https://www.uscis.gov/sites/default/files/document/forms/i-821d.pdf"),
    (2, G.MAIN, "I-765", "Application for Employment Authorization",
     "This is the application for your new work permit.",
     "Everyone renewing DACA. It is filed with Form I-821D, never on its own.",
     "USCIS updates this form from time to time and rejects old versions. "
     "Always download it fresh from the official page.",
     "https://www.uscis.gov/i-765",
     "https://www.uscis.gov/sites/default/files/document/forms/i-765.pdf"),
    (3, G.MAIN, "I-765WS", "Form I-765 Worksheet",
     "A one-page worksheet where you list your yearly income, your yearly "
     "expenses, and the value of what you own.",
     "Everyone renewing DACA.",
     "You do not need to send proof of the numbers, but they should be honest "
     "and reasonable.",
     "https://www.uscis.gov/i-765",
     "https://www.uscis.gov/sites/default/files/document/forms/i-765ws.pdf"),
] + paper_and_after_forms(4)


class Command(BaseCommand):
    help = "Seed DACA renewal: packages, steps, documents, forms and questions."

    def add_arguments(self, parser):
        add_price_argument(parser)

    def handle(self, *args, **options):
        app, tiers = seed_application(
            self, options, code=CODE, application=APPLICATION, packages=PACKAGES,
            steps=STEPS, categories=CATEGORIES, forms=FORMS,
        )
        if not app:
            return
        self._questions(app, tiers)
        self.stdout.write(self.style.SUCCESS("DACA renewal is ready."))

    def _questions(self, app, tiers):
        b = QuestionBuilder(self, app, tiers)
        if not b.empty:
            return
        follow_up = " Leave your details below and someone will follow up with you."

        q = b.question(1, "Have you been approved for DACA before?")
        b.option(q, "Yes, and I have DACA now", "current", 0)
        b.option(q, "Yes, and it expired less than 1 year ago", "expired_recent", 1, flag=1)
        b.option(q, "Yes, but it expired more than 1 year ago", "expired_old", 2,
                 stop="When DACA has been expired for more than 1 year, USCIS treats "
                      "the request as a first-time request, and right now it cannot "
                      "approve first-time requests. An attorney can tell you what "
                      "your options are." + follow_up)
        b.option(q, "No, this would be my first time", "never", 3,
                 stop="This service is for renewing DACA. USCIS accepts first-time "
                      "requests but cannot approve them right now because of a "
                      "court order, so we do not want you to pay for one. An "
                      "attorney can tell you what your options are." + follow_up)

        q = b.question(2, "When does your DACA expire?",
                       help_text="The date is on your work permit card and on your "
                                 "last DACA approval notice.")
        b.option(q, "In the next 5 months", "soon", 0)
        b.option(q, "More than 5 months from now", "later", 1)
        b.option(q, "It already expired", "expired", 2, flag=1)

        q = b.question(3, "Since your last DACA approval, have you been arrested, "
                          "charged, or convicted of any crime, even if it was "
                          "dismissed?", boolean=True)
        b.option(q, "No", "no", 0)
        b.option(q, "Yes", "yes", 1, flag=3)

        q = b.question(4, "Since your last DACA approval, have you left the United States?",
                       help_text="“Advance parole” is written permission from USCIS "
                                 "to travel and come back.")
        b.option(q, "No", "no", 0)
        b.option(q, "Yes, with advance parole", "parole", 1, flag=1)
        b.option(q, "Yes, without advance parole", "no_parole", 2, flag=3)

        q = b.question(5, "Are you in immigration court (removal or deportation) "
                          "proceedings right now?")
        b.option(q, "No", "no", 0)
        b.option(q, "Yes", "yes", 1, flag=3)
        b.option(q, "I'm not sure", "unsure", 2, flag=2)

        q = b.question(6, "How much help would you like?")
        b.option(q, "I'm confident doing it myself", "diy", 0, tier=Tier.Level.DIY)
        b.option(q, "I'd like an attorney to review everything before I file", "review", 1,
                 tier=Tier.Level.REVIEW)
        b.option(q, "I want an attorney to prepare and file it for me", "full", 2,
                 tier=Tier.Level.FULL_SERVICE)
        b.option(q, "I'm not sure", "unsure", 3)
        b.finish()
