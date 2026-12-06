"""
Seed EVERYTHING for the I-765 work permit application.

Run with:  python manage.py seed_i765
Requires:  python manage.py seed_catalog   (creates the shared tiers first)

WHO IT COVERS AT LAUNCH (a default, pending the firm's decision):
  * people with a pending green card application (Form I-485), and
  * people renewing or replacing a work permit they already have.
DACA holders are sent to the DACA Renewal service, which already includes the
work permit. Pending asylum and every other situation stop with "someone will
follow up", because the rules and documents differ. To support another
situation, add an answer to question 1 in the admin (or here) and remove its
stop message.

PRICES (set by the firm, December 2026):
    regular:       DIY $185, Attorney Review $545, Full Service $1,360
    introductory:  DIY $125, Attorney Review $325, Full Service $600
The client is charged the introductory price; the regular price is shown
crossed out. Prices exclude government filing fees. Attorney Review is marked
as the recommended package.

Prices are only written when a package is first created. To force the prices
in this file onto an existing database:  python manage.py seed_i765 --set-prices

Idempotent: safe to run repeatedly.
"""

from django.core.management.base import BaseCommand

from catalog.models import OfficialForm, Tier
from catalog.seeding import (
    QuestionBuilder, add_price_argument, paper_and_after_forms, seed_application,
)

CODE = "I-765"

APPLICATION = dict(
    name="Work Permit", order=5, is_active=True,
    description="Application for Employment Authorization (work permit).",
    slug="work-permit",
    public_name="Work Permit",
    headline="Get or renew my work permit",
    summary="Apply for a work permit, or renew or replace the one you have, with "
            "a clear guide and as much attorney help as you choose.",
    who_for="You applied for a green card and want to work while you wait\n"
            "Your work permit is expiring, or has expired\n"
            "Your work permit was lost, stolen, or damaged",
    journey_label="work permit application",
    main_form_code="I-765",
    main_form_name="Application for Employment Authorization",
    not_eligible_heading="This isn't the right service for you",
    result_tip="A work permit is also called an Employment Authorization "
               "Document, or EAD.",
    has_study_resources=False,
)

COMMON_FEATURES = (
    "Step-by-step guide to your work permit application\n"
    "The latest official form, explained in plain English\n"
    "A document checklist built for your situation\n"
    "A filing packet with clear how-to-file instructions\n"
)
PACKAGES = {
    Tier.Level.DIY: (
        12500, 18500, False, "You prepare and file it yourself, with a clear guide",
        COMMON_FEATURES + "You prepare and file everything yourself",
    ),
    Tier.Level.REVIEW: (
        32500, 54500, True, "A licensed attorney checks everything before you file",
        COMMON_FEATURES +
        "A licensed attorney reviews your application and documents before you file\n"
        "1 one-on-one attorney meeting (up to 1 hour)",
    ),
    Tier.Level.FULL_SERVICE: (
        60000, 136000, False, "Your attorney prepares and files it for you",
        "Your attorney prepares your application for you\n"
        "Your attorney files it with USCIS on your behalf\n"
        "A document checklist built for your situation\n"
        "A copy of everything that was filed, for your records",
    ),
}

STEPS = [
    (1, "Introduction",
     "Here's what happens, in order, so nothing catches you by surprise.",
     False, False, False, False, False,
     "Applying for a work permit is a short process with clear stages. Here is "
     "the whole thing, so you always know where you are:\n\n"
     "1. <strong>Fill out your application</strong>. This is Form I-765.\n"
     "2. <strong>Gather your documents</strong>. Most people only need a few.\n"
     "3. <strong>File</strong> your application with USCIS, the government agency "
     "that issues work permits.\n"
     "4. <strong>Track your case</strong> while USCIS works on it.\n"
     "5. <strong>Receive your work permit</strong> in the mail.\n\n"
     "There is normally no interview and no test."
     "{% if case.package.tier.includes_representation %}"
     "\n\nWith your package, your attorney prepares and files your application "
     "for you. Your part is to give us your information and documents."
     "{% elif case.package.tier.includes_document_review %}"
     "\n\nWith your package, a licensed attorney reviews your application and "
     "documents before you file."
     "{% else %}"
     "\n\nYou are doing this yourself, and this guide walks you through every step."
     "{% endif %}",
     [("About work permits (USCIS)", "https://www.uscis.gov/i-765")]),

    (2, "Fill out your application",
     "Complete Form I-765, the application for a work permit.",
     False, True, False, False, True,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney prepares Form I-765 for you. You do not need to fill it out "
     "yourself. If you have already started one, you can upload it below so "
     "your attorney can use it."
     "{% else %}"
     "Form I-765 is the official application for a work permit.\n\n"
     "1. <strong>Download</strong> the blank form below.\n"
     "2. <strong>Fill it out completely.</strong> The form asks for your "
     "<strong>eligibility category</strong>, a short code in parentheses that "
     "says why you can get a work permit. For a pending green card application "
     "it is <strong>(c)(9)</strong>. If you are renewing, use the same code that "
     "is printed on your current card.\n"
     "3. <strong>Upload it here.</strong> Do not send it to the government yet. You "
     "do that later, at the File step.\n\n"
     "Your name, date of birth, and A-Number (if you have one) should match "
     "your other immigration papers."
     "{% endif %}",
     []),

    (3, "Gather your documents",
     "Upload the few documents that go with your application.",
     True, False, False, False, False, "", []),

    (4, "Meet with your attorney",
     "Go over your application and documents together before filing.",
     False, False, False, True, False,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney will go over your situation with you and confirm everything "
     "needed to prepare and file your application. Book a time below."
     "{% else %}"
     "Your package includes a one-on-one meeting with a licensed attorney "
     "({{ meetings_note }}). Use it to ask questions and to go over your "
     "application before you file. Book a time below."
     "{% endif %}",
     []),

    (5, "File your application",
     "Send your application to USCIS.",
     False, True, True, False, False,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney files your application with USCIS for you. You do not need "
     "to send anything yourself. This step is marked complete once it has been "
     "filed."
     "{% else %}"
     "<strong>You're ready to file.</strong> Everything you prepared is in your "
     "<strong>Filing packet</strong>, in the menu on the left.\n\n"
     "1. Open your Filing packet and choose <strong>How to file</strong>. It walks "
     "you through every step.\n"
     "2. File your application.\n"
     "3. Come back here and mark this step complete.\n\n"
     "The government's filing fee is paid directly to USCIS. It is separate "
     "from what you paid LexImmigrate, and the amount depends on your "
     "eligibility category."
     "{% endif %}",
     [("Check the current filing fee", "https://www.uscis.gov/forms/filing-fees")]),

    (6, "Track your case",
     "Keep your receipt notice and watch for updates from USCIS.",
     False, False, False, False, False,
     "After you file, USCIS sends you a <strong>receipt notice</strong>. It has "
     "your receipt number: 3 letters followed by 10 numbers. Keep this notice "
     "somewhere safe.\n\n"
     "<strong>USCIS may schedule a fingerprint appointment.</strong> They call it "
     "a biometrics appointment. If you get a notice for one, bring the notice and "
     "a photo ID.\n\n"
     "<strong>If you move,</strong> tell USCIS right away so your card goes to "
     "the right address.",
     [("Check your case status", "https://egov.uscis.gov/"),
      ("See typical wait times", "https://egov.uscis.gov/processing-times/"),
      ("Change your address with USCIS", "https://www.uscis.gov/addresschange")]),

    (7, "Receive your work permit",
     "Your work permit card arrives by mail.",
     False, False, False, False, False,
     "When USCIS approves your application, your work permit card is mailed "
     "to you.\n\n"
     "When it arrives:\n\n"
     "- <strong>Check every detail</strong>: your name, date of birth, and the "
     "dates on the card. If something is wrong, reach out through Get Help.\n"
     "- <strong>Write down the expiration date</strong>, and plan ahead to "
     "renew it if you will still need it.\n"
     "- <strong>Keep it safe</strong>, and make a copy of both sides for your "
     "records.\n\n"
     "If a long time passes and your card has not arrived, or USCIS asks you "
     "for more information, "
     "{% if case.package.tier.includes_representation %}"
     "your attorney will handle it."
     "{% else %}"
     "reach out through <strong>Get Help</strong> and a real person will help "
     "you understand what to do next."
     "{% endif %}",
     [("Check your case status", "https://egov.uscis.gov/")]),
]

CATEGORIES = [
    (1, "A government photo ID", True, True,
     "A copy of your passport photo page, or another government-issued ID "
     "with your photo, such as a consular ID or a driver's license.",
     False, "", ""),
    (2, "A passport-style photo", True, True,
     "A recent color photo of you, 2 by 2 inches, with a white background, "
     "like a passport photo. If you file by mail you send two printed copies.",
     False, "", ""),
    (3, "Proof of why you qualify", True, True,
     "The paper that shows your eligibility category. For a pending green "
     "card application, this is the receipt notice for your Form I-485 "
     "(it is called Form I-797).",
     False, "", ""),
    (4, "Your current or most recent work permit", False, True,
     "Only if you are renewing or replacing a work permit: a copy of both "
     "sides of the card. If it was lost or stolen, upload any copy you have.",
     False, "", ""),
    (5, "Your arrival record (Form I-94)", False, True,
     "Only if you have one: the record of your last arrival in the U.S. "
     "You can print it for free from the official I-94 website.",
     False, "", ""),

    (10, "Completed Form I-765 (your application draft)", True, False,
     "Your work permit application. Fill it out completely, save it as a "
     "PDF, and upload it here. Do not send it to the government yet.",
     True, "https://www.uscis.gov/i-765", "I-765"),
]

G = OfficialForm.Group
FORMS = [
    (1, G.MAIN, "I-765", "Application for Employment Authorization",
     "This is the application for a work permit. It asks who you are and why "
     "you qualify for one.",
     "Everyone applying for, renewing, or replacing a work permit.",
     "USCIS updates this form from time to time and rejects old versions. "
     "Always download it fresh from the official page.",
     "https://www.uscis.gov/i-765",
     "https://www.uscis.gov/sites/default/files/document/forms/i-765.pdf"),
] + paper_and_after_forms(2)


class Command(BaseCommand):
    help = "Seed the I-765 work permit: packages, steps, documents, forms and questions."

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
        self.stdout.write(self.style.SUCCESS("I-765 work permit is ready."))

    def _questions(self, app, tiers):
        b = QuestionBuilder(self, app, tiers)
        if not b.empty:
            return
        follow_up = " Leave your details below and someone will follow up with you."

        q = b.question(1, "Which of these describes you?")
        b.option(q, "I applied for a green card (Form I-485) and it is still pending",
                 "pending_green_card", 0)
        b.option(q, "I have a work permit and need to renew or replace it", "renew", 1)
        b.option(q, "I have DACA", "daca", 2,
                 stop="A DACA renewal already includes your work permit, so you do "
                      "not need this service. Go back to Start here and choose "
                      "DACA Renewal instead.")
        b.option(q, "I have a pending asylum application", "asylum", 3,
                 stop="Work permits based on asylum have their own waiting period "
                      "and rules, so an attorney should look at your case first."
                      + follow_up)
        b.option(q, "Something else, or I'm not sure", "other", 4,
                 stop="There are many different reasons a person can get a work "
                      "permit, and each has its own rules. An attorney can tell "
                      "you which one fits you." + follow_up)

        q = b.question(2, "Have you ever been arrested, cited, charged, or convicted "
                          "of any crime, even if it was dismissed or expunged?",
                       boolean=True)
        b.option(q, "No", "no", 0)
        b.option(q, "Yes", "yes", 1, flag=2)

        q = b.question(3, "Are you in immigration court (removal or deportation) "
                          "proceedings right now?")
        b.option(q, "No", "no", 0)
        b.option(q, "Yes", "yes", 1, flag=3)
        b.option(q, "I'm not sure", "unsure", 2, flag=2)

        q = b.question(4, "How much help would you like?")
        b.option(q, "I'm confident doing it myself", "diy", 0, tier=Tier.Level.DIY)
        b.option(q, "I'd like an attorney to review everything before I file", "review", 1,
                 tier=Tier.Level.REVIEW)
        b.option(q, "I want an attorney to prepare and file it for me", "full", 2,
                 tier=Tier.Level.FULL_SERVICE)
        b.option(q, "I'm not sure", "unsure", 3)
        b.finish()
