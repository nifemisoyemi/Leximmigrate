"""
Seed EVERYTHING for the I-90 application (renew or replace a green card).

Run with:  python manage.py seed_i90
Requires:  python manage.py seed_catalog   (creates the shared tiers first)

One command on purpose: the citizenship (N-400) data grew across four seed
commands. A new application is easier to reason about, and to deploy, as one
file: the application itself, its packages, its journey steps, its document
checklist, its forms library, and its eligibility questions.

Packages: I-90 has THREE packages, not four. The Enhanced tier's extra value
is interview and test preparation, and a green card renewal normally has no
interview and no test. So there is no I-90 Enhanced package.

PRICES: DIY $150, Attorney Review $375, Full Service $970 (set by the firm,
November 2026). A price is only written when a package is first created, so a
price changed later in the admin is never overwritten. To force the prices in
this file onto a database that already has the packages, run:

    python manage.py seed_i90 --set-prices

Idempotent: safe to run repeatedly. Everything except prices and the
questionnaire is updated to match this file. The questionnaire is only seeded
when it has no questions yet (existing leads point at its questions).
"""

from django.core.management.base import BaseCommand

from catalog.models import (
    ApplicationType, DocumentCategory, OfficialForm, Package, Question,
    QuestionOption, Questionnaire, ResourceCard, Tier, WorkflowStepTemplate,
)

CODE = "I-90"

# --- Packages ---------------------------------------------------------------
# level -> (price in cents, tagline, features one per line)
COMMON_FEATURES = (
    "Step-by-step guide to renewing or replacing your green card\n"
    "The latest official forms, explained in plain English\n"
    "A document checklist built for your situation\n"
    "A filing packet with clear how-to-file instructions\n"
)
PACKAGES = {
    Tier.Level.DIY: (
        15000, "You prepare and file it yourself, with a clear guide",
        COMMON_FEATURES +
        "You prepare and file everything yourself",
    ),
    Tier.Level.REVIEW: (
        37500, "A licensed attorney checks everything before you file",
        COMMON_FEATURES +
        "A licensed attorney reviews your application and documents before you file\n"
        "1 one-on-one attorney meeting (up to 1 hour)",
    ),
    Tier.Level.FULL_SERVICE: (
        97000, "Your attorney prepares and files it for you",
        "Your attorney prepares your application for you\n"
        "Your attorney files it with USCIS on your behalf\n"
        "A document checklist built for your situation\n"
        "A copy of everything that was filed, for your records",
    ),
}

# --- Journey steps ------------------------------------------------------------
# (order, title, description, is_document_gate, firm_performed_for_full_service,
#  requires_review_to_unlock, requires_attorney_meeting, is_application_step,
#  body, resource_cards)
#
# body supports the same {% if case.package.tier.* %} tags as the N-400 steps.
STEPS = [
    (1, "Introduction",
     "Here's what happens, in order, so nothing catches you by surprise.",
     False, False, False, False, False,
     "Getting a new green card is a short process with clear stages. Here is "
     "the whole thing, so you always know where you are:\n\n"
     "1. <strong>Fill out your application</strong>. This is Form I-90.\n"
     "2. <strong>Gather your documents</strong>. Most people only need one or two.\n"
     "3. <strong>File</strong> your application with USCIS, the government agency "
     "that issues green cards.\n"
     "4. <strong>Track your case</strong> while USCIS works on it.\n"
     "5. <strong>Receive your new card</strong> in the mail.\n\n"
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
     [("How replacing a green card works (USCIS)",
       "https://www.uscis.gov/green-card/after-we-grant-your-green-card/replace-your-green-card")]),

    (2, "Fill out your application",
     "Complete Form I-90, the application for a new green card.",
     False, True, False, False, True,
     "{% if case.package.tier.includes_representation %}"
     "Your attorney prepares Form I-90 for you. You do not need to fill it out "
     "yourself. If you have already started one, you can upload it below so "
     "your attorney can use it."
     "{% else %}"
     "Form I-90 is the official application for a new green card.\n\n"
     "1. <strong>Download</strong> the blank form below.\n"
     "2. <strong>Fill it out completely.</strong> The form asks why you need a new "
     "card. Pick the one reason that matches your situation.\n"
     "3. <strong>Upload it here.</strong> Do not send it to the government yet. You "
     "do that later, at the File step.\n\n"
     "Your name, date of birth, and A-Number must match your current green "
     "card exactly, unless you are changing them."
     "{% endif %}",
     []),

    (3, "Gather your documents",
     "Upload the few documents that go with your application.",
     True, False, False, False, False,
     "", []),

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
     "you through every step, including how to create your free USCIS account.\n"
     "2. File your application.\n"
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
     "<strong>If you are renewing an expiring or expired card:</strong> the "
     "receipt notice extends your old card. Carry the notice together with your "
     "old card as proof of your status until the new one arrives.\n\n"
     "<strong>USCIS may schedule a fingerprint appointment.</strong> They call it "
     "a biometrics appointment. If you get a notice for one, bring the notice and "
     "a photo ID.\n\n"
     "<strong>If you move,</strong> tell USCIS right away so your new card goes to "
     "the right address.",
     [("Check your case status", "https://egov.uscis.gov/"),
      ("See typical wait times", "https://egov.uscis.gov/processing-times/"),
      ("How the receipt notice extends your card (USCIS)",
       "https://www.uscis.gov/newsroom/alerts/uscis-extends-green-card-validity-extension-to-36-months-for-green-card-renewals"),
      ("Change your address with USCIS", "https://www.uscis.gov/addresschange")]),

    (7, "Receive your new card",
     "Your new green card arrives by mail.",
     False, False, False, False, False,
     "When USCIS approves your application, your new green card is mailed to "
     "you.\n\n"
     "When it arrives:\n\n"
     "- <strong>Check every detail</strong>: your name, date of birth, and the "
     "dates on the card. If something is wrong, reach out through Get Help.\n"
     "- <strong>Sign it</strong> if there is a place for your signature.\n"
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

# --- Document checklist ---------------------------------------------------------
# (order, name, required, allows_multiple, description, is_form, form_url, form_code)
CATEGORIES = [
    (1, "Your green card, or a photo ID", True, True,
     "A copy of both sides of your green card. If your card was lost, stolen, "
     "or destroyed, upload a government-issued photo ID instead, such as your "
     "passport or driver's license.",
     False, "", ""),

    (2, "Legal name change documents", False, True,
     "Only if your name has changed since your card was issued: the document "
     "that changed it, such as a marriage certificate, divorce decree, or "
     "court order.",
     False, "", ""),

    (3, "Proof of the correct information", False, True,
     "Only if your card has a mistake on it: a document showing the correct "
     "information, such as your birth certificate or passport.",
     False, "", ""),

    (4, "The notice for the card you never received", False, True,
     "Only if USCIS approved a card for you and it never arrived: a copy of "
     "the approval or receipt notice you got from USCIS, plus a photo ID.",
     False, "", ""),

    # --- Forms (shown on the Application step, not the Documents page) -----
    (10, "Completed Form I-90 (your application draft)", True, False,
     "Your green card application. Fill it out completely, save it as a "
     "PDF, and upload it here. Do not send it to the government yet.",
     True, "https://www.uscis.gov/i-90", "I-90"),

    (11, "Form I-912: request for a fee waiver", False, False,
     "Only if you are asking USCIS to waive the filing fee because of low "
     "income or public benefits. Note: filing with a fee waiver must be done "
     "by mail, not online.",
     True, "https://www.uscis.gov/i-912", "I-912"),
]

# --- Forms library --------------------------------------------------------------
G = OfficialForm.Group
FORMS = [
    # (order, group, code, name, summary, who_needs, tip, url, pdf_url)
    # url = the form's page on uscis.gov; pdf_url = the blank form itself.
    (1, G.MAIN, "I-90", "Application to Replace Permanent Resident Card",
     "This is the application for a new green card. It asks who you are and "
     "why you need a new card.",
     "Everyone renewing or replacing a 10-year green card.",
     "You can fill it out online in a free USCIS account, or print it and mail "
     "it. If you are asking for a fee waiver, you must file on paper by mail.",
     "https://www.uscis.gov/i-90",
     "https://www.uscis.gov/sites/default/files/document/forms/i-90.pdf"),

    (2, G.SITUATIONAL, "I-912", "Request for Fee Waiver",
     "Asks USCIS to let you apply without paying the filing fee.",
     "Only people who cannot afford the fee, for example because of low "
     "income or because they receive certain public benefits.",
     "It must be mailed together with a paper Form I-90. It cannot be filed "
     "online, and it cannot be sent later on its own. Remember to sign it.",
     "https://www.uscis.gov/i-912",
     "https://www.uscis.gov/sites/default/files/document/forms/i-912.pdf"),

    (3, G.PAPER, "G-1450", "Authorization for Credit Card Transactions",
     "Lets you pay the filing fee by credit card when you mail your "
     "application.",
     "Only people filing on paper who want to pay by card. The card must be "
     "from a U.S. bank.",
     "Put it on top of your application. If you file online, you pay inside "
     "your USCIS account and do not need this form.",
     "https://www.uscis.gov/g-1450",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1450.pdf"),

    (4, G.PAPER, "G-1650", "Authorization for ACH Transactions",
     "Lets you pay the filing fee straight from a U.S. bank account when you "
     "mail your application.",
     "Only people filing on paper who want to pay from their bank account "
     "instead of a card.",
     "If you file online, you pay inside your USCIS account and do not need "
     "this form.",
     "https://www.uscis.gov/g-1650",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1650.pdf"),

    (5, G.PAPER, "G-1145", "e-Notification of Application/Petition Acceptance",
     "Asks USCIS to send you a text message or email when they receive your "
     "mailed application.",
     "Optional. Helpful for anyone filing on paper who wants to know the "
     "application arrived.",
     "Clip it to the front of the first page of your application.",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf",
     "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf"),

    (6, G.AFTER, "AR-11", "Change of Address",
     "Tells USCIS your new address after you move.",
     "Anyone who moves while their application is waiting.",
     "Do this as soon as you move. Your new card is mailed to the address "
     "USCIS has for you. The fastest way is to change your address online.",
     "https://www.uscis.gov/addresschange",
     ""),
]


class Command(BaseCommand):
    help = "Seed the I-90 application: packages, steps, documents, forms and questions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--set-prices", action="store_true",
            help="Overwrite existing package prices with the prices in this file.",
        )

    def handle(self, *args, **options):
        tiers = {t.level: t for t in Tier.objects.all()}
        if not tiers:
            self.stderr.write("No tiers found. Run seed_catalog first.")
            return

        # --- The application itself ----------------------------------------
        app, created = ApplicationType.objects.update_or_create(
            code=CODE,
            defaults=dict(
                name="Green Card Renewal or Replacement", order=2, is_active=True,
                description="Application to renew or replace a Permanent Resident Card.",
                slug="green-card",
                public_name="Green Card Renewal or Replacement",
                headline="Renew or replace my green card",
                summary="Get a new green card when yours is expiring, expired, lost, "
                        "stolen, damaged, or has wrong information on it.",
                who_for="Your 10-year green card expires within 6 months, or has "
                        "already expired\n"
                        "Your green card was lost, stolen, or damaged\n"
                        "Your name or other information has changed, or the card has "
                        "a mistake\n"
                        "USCIS mailed you a card and it never arrived",
                journey_label="green card renewal",
                main_form_code="I-90",
                main_form_name="Application to Replace Permanent Resident Card",
                not_eligible_heading="This isn't the right application for you",
                result_tip="Have you had your green card for 5 years, or 3 years if "
                           "you are married to a U.S. citizen? You may be able to "
                           "apply for citizenship instead of renewing your card. "
                           "You can check for free from the Start here page.",
                has_study_resources=False,
            ),
        )
        self.stdout.write(("Created " if created else "Updated ") + f"application type: {CODE}")

        # --- Packages (price only set on first creation) -------------------
        for level, (price, tagline, features) in PACKAGES.items():
            package, created = Package.objects.get_or_create(
                application_type=app, tier=tiers[level],
                defaults=dict(price_cents=price, is_active=True),
            )
            package.tagline = tagline
            package.features = features
            if options["set_prices"]:
                package.price_cents = price
            # Attorney Review is the package the firm recommends.
            package.is_recommended = (level == Tier.Level.REVIEW)
            package.save(update_fields=["tagline", "features", "price_cents", "is_recommended"])
            self.stdout.write(("Created " if created else "Updated ")
                              + f"package: {CODE} {tiers[level].name} ({package.price_display})")

        # --- Journey steps ---------------------------------------------------
        for (order, title, desc, gate, firm, review_gate, needs_meeting,
             is_app, body, cards) in STEPS:
            step, created = WorkflowStepTemplate.objects.update_or_create(
                application_type=app, order=order,
                defaults=dict(title=title, description=desc,
                              is_document_gate=gate, firm_performed_for_full_service=firm,
                              requires_review_to_unlock=review_gate,
                              requires_attorney_meeting=needs_meeting,
                              is_application_step=is_app, body=body),
            )
            step.resource_cards.all().delete()
            for i, (label, url) in enumerate(cards):
                ResourceCard.objects.create(step=step, order=i, label=label, url=url)
            self.stdout.write(("Created " if created else "Updated ") + f"step {order}: {title}")

        # --- Document checklist ----------------------------------------------
        for order, name, required, multiple, desc, is_form, form_url, form_code in CATEGORIES:
            DocumentCategory.objects.update_or_create(
                application_type=app, order=order,
                defaults=dict(name=name, description=desc, is_required=required,
                              allows_multiple=multiple, is_form=is_form,
                              form_url=form_url, form_code=form_code),
            )
        self.stdout.write(f"Seeded {len(CATEGORIES)} document categories.")

        # --- Forms library -----------------------------------------------------
        for order, group, code, name, summary, who_needs, tip, url, pdf_url in FORMS:
            OfficialForm.objects.update_or_create(
                application_type=app, code=code,
                defaults=dict(order=order, group=group, name=name, summary=summary,
                              who_needs=who_needs, tip=tip, url=url, pdf_url=pdf_url),
            )
        self.stdout.write(f"Seeded {len(FORMS)} official forms.")

        # --- Eligibility questions ---------------------------------------------
        self._seed_questionnaire(app, tiers)

        self.stdout.write(self.style.SUCCESS("I-90 application is ready."))

    def _seed_questionnaire(self, app, tiers):
        questionnaire, _ = Questionnaire.objects.get_or_create(
            application_type=app, version=1, defaults={"is_active": True}
        )
        if questionnaire.questions.exists():
            self.stdout.write("I-90 questions already exist. Edit them in the admin, "
                              "or delete them there first to re-seed.")
            return

        SINGLE, BOOLEAN = Question.Kind.SINGLE, Question.Kind.BOOLEAN

        def add_q(order, text, kind=SINGLE, help_text=""):
            return Question.objects.create(
                questionnaire=questionnaire, order=order, text=text, kind=kind,
                help_text=help_text,
            )

        def add_opt(question, label, value, order=0, *, disq=False, stop="",
                    flag=False, strength=1, tier=None):
            return QuestionOption.objects.create(
                question=question, label=label, value=value, order=order,
                is_disqualifying=disq, stop_message=stop,
                is_flag=flag, flag_strength=strength,
                recommends_tier=tiers.get(tier) if tier else None,
            )

        q1 = add_q(1, "Do you have a green card (are you a lawful permanent resident)?", BOOLEAN)
        add_opt(q1, "Yes", "yes", 0)
        add_opt(q1, "No", "no", 1, disq=True,
                stop="This application is only for people who already have a green "
                     "card. There may be another path that fits your situation.")

        q2 = add_q(2, "Is your green card a 2-year card?",
                   help_text="Most green cards last 10 years. Some people first get a "
                             "2-year “conditional” card, usually through a recent "
                             "marriage or an investment. Check the “Card Expires” "
                             "date on the front of your card.")
        add_opt(q2, "No, it is a 10-year card (or it has no expiration date)", "no", 0)
        add_opt(q2, "Yes, it is a 2-year card", "yes", 1, disq=True,
                stop="A 2-year conditional green card is not renewed with this "
                     "application. You need a different form to remove the "
                     "conditions on your residence, and it has a strict deadline. "
                     "Leave your details below and someone will follow up with you.")
        add_opt(q2, "I'm not sure", "unsure", 2, flag=True)

        q3 = add_q(3, "Why do you need a new card?")
        add_opt(q3, "It is expiring soon, or it has already expired", "expiring", 0)
        add_opt(q3, "It was lost, stolen, or damaged", "lost", 1)
        add_opt(q3, "My name or other information has changed", "name_change", 2)
        add_opt(q3, "The card has a mistake on it", "mistake", 3, flag=True)
        add_opt(q3, "USCIS mailed me a card and it never arrived", "never_received", 4, flag=True)

        q4 = add_q(4, "Since you got your green card, have you taken any single trip "
                      "outside the U.S. of 6 months or longer?")
        add_opt(q4, "No", "no", 0)
        add_opt(q4, "Yes", "yes", 1, flag=True)
        add_opt(q4, "I'm not sure", "unsure", 2, flag=True)

        q5 = add_q(5, "Have you ever been arrested, cited, charged, or convicted of any "
                      "crime, even if it was dismissed or expunged?", BOOLEAN)
        add_opt(q5, "No", "no", 0)
        add_opt(q5, "Yes", "yes", 1, flag=True, strength=2)

        q6 = add_q(6, "How much help would you like?")
        add_opt(q6, "I'm confident doing it myself", "diy", 0, tier=Tier.Level.DIY)
        add_opt(q6, "I'd like an attorney to review everything before I file", "review", 1,
                tier=Tier.Level.REVIEW)
        add_opt(q6, "I want an attorney to prepare and file it for me", "full", 2,
                tier=Tier.Level.FULL_SERVICE)
        add_opt(q6, "I'm not sure", "unsure", 3)

        questionnaire.is_active = True
        questionnaire.save()
        self.stdout.write(f"Seeded {questionnaire.questions.count()} eligibility questions.")
