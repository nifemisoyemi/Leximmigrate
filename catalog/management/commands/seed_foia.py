"""
Seed EVERYTHING for the immigration records request (FOIA).

Run with:  python manage.py seed_foia

What this product is: the client chooses which government agencies to ask
(USCIS, CBP, ICE, FBI), pays one price, signs one form, and uploads a photo
ID. Our team sends the requests and delivers the records in the portal.

Pricing (December 2026): each immigration agency (USCIS, CBP, ICE) is $250.
All three together are $700 (a bundle price, $50 less than buying them one
by one). The FBI background check is a $100 add-on, bought together with at
least one of the others. Each agency's price is stored on the agency; the
bundle price is stored on the package.

The FBI is different: it releases a person's record to that person, using
their fingerprints. So clients who choose the FBI get one extra step with
instructions for requesting it themselves.

How that differs from the other applications:
  - One package ("Flat Fee"), not levels. No add-ons yet.
  - `firm_files=True`: the firm sends the request for every client, so there
    is no filing packet, and the client cannot tick off the step the firm
    performs. Staff complete it from the admin (Cases > "Mark our current step
    as done").
  - One document category is `is_firm_provided`: staff upload the records
    there from the admin (Documents > Add document), and the client is
    emailed that the file is ready.

Prices are only written when the package is first created, so a price changed
later in the admin is never overwritten. To force the prices in this file onto
a database that already has the package, run:

    python manage.py seed_foia --set-prices

Idempotent: safe to run repeatedly. The questionnaire is only seeded when it
has no questions yet.
"""

from django.core.management.base import BaseCommand

from catalog.models import (
    ApplicationType, DocumentCategory, OfficialForm, Package, Question,
    QuestionOption, Questionnaire, ResourceCard, ServiceOption, Tier,
    WorkflowStepTemplate,
)

CODE = "FOIA"
PRICE_CENTS = 25000              # the "starting at" price shown on cards (one agency)
ALL_AGENCIES_PRICE_CENTS = 70000 # USCIS + CBP + ICE together

# The agencies a client can choose at checkout.
# (order, code, name, description, is_default, price in cents, is_addon)
AGENCIES = [
    (1, "USCIS", "USCIS: your immigration file",
     "The main file on your immigration history: applications you filed, "
     "notices you were sent, and decisions on your case.", True, 25000, False),
    (2, "CBP", "CBP: border and travel records",
     "Customs and Border Protection keeps records of your entries into and "
     "exits from the United States, and of any contact at the border.", False, 25000, False),
    (3, "ICE", "ICE: enforcement records",
     "Immigration and Customs Enforcement keeps records of any detention, "
     "deportation case, or other enforcement action.", False, 25000, False),
    (4, "FBI", "FBI: background check",
     "Your FBI record lists any arrests reported to the FBI. This one needs "
     "your fingerprints, so you request it yourself and we walk you through it.",
     False, 10000, True),
]

FBI_REQUEST_URL = "https://www.edo.cjis.gov/"
FBI_FAQ_URL = ("https://www.fbi.gov/how-we-can-help-you/more-fbi-services-and-information/"
               "identity-history-summary-checks/identity-history-summary-checks-faqs")

G639_URL = "https://www.uscis.gov/sites/default/files/document/forms/g-639.pdf"
USCIS_RECORDS_URL = ("https://www.uscis.gov/records/"
                     "request-records-through-the-freedom-of-information-act-or-privacy-act")

PACKAGE_TAGLINE = "We request your records for you."
PACKAGE_FEATURES = (
    "You choose the agencies: USCIS, CBP, ICE, and the FBI\n"
    "We send your records requests for you\n"
    "We check your form and ID before anything is sent\n"
    "Your records are delivered to your secure online portal\n"
    "Email updates at each step\n"
    "A plain-English guide to the one form you sign"
)

# (order, title, description, is_document_gate, firm_performed_for_full_service,
#  requires_review_to_unlock, requires_attorney_meeting, is_application_step,
#  body, resource_cards, only_for_option_code)
STEPS = [
    (1, "Introduction",
     "Here's what happens, in order, so nothing catches you by surprise.",
     False, False, False, False, False,
     "The U.S. government keeps a file on everyone who has gone through the "
     "immigration system. You have the right to ask for a copy of yours. That "
     "request is often called a FOIA request.\n\n"
     "We do the requesting for you. Here is the whole process:\n\n"
     "1. <strong>You sign one form.</strong> It tells the government who you are "
     "and gives us permission to ask for your records.\n"
     "2. <strong>You upload a photo ID.</strong>\n"
     "3. <strong>We send your request</strong> to each government agency you "
     "chose.\n"
     "4. <strong>We deliver your records</strong> to this portal as each agency "
     "releases them.\n\n"
     "Your part takes a few minutes. After that, the waiting is on the "
     "government's side, and we will email you whenever something changes.",
     [("How records requests work (USCIS)", USCIS_RECORDS_URL)], None),

    (2, "Sign your request form",
     "Fill out and sign the one form we need from you.",
     False, False, False, False, True,
     "The form is called <strong>Form G-639</strong>. Download it using the link "
     "below, fill it out, sign it, and upload it here.\n\n"
     "<strong>How to fill it out:</strong>\n\n"
     "- Use your own information, written exactly as it appears on your "
     "immigration documents: your full name, any other names you have used, "
     "your date of birth, and your country of birth.\n"
     "- Include your <strong>A-Number</strong> if you have one. It is the 7, 8, or "
     "9 digit number on a green card or on notices from USCIS. If you do not "
     "have one, leave it blank.\n"
     "- <strong>Sign and date it.</strong> Your signature is what gives us "
     "permission to request your records. Without it, the government will not "
     "release them to us.\n\n"
     "You can print the form and sign it by hand, then scan it or take a clear "
     "photo of every page.",
     [], None),

    (3, "Upload your photo ID",
     "A photo ID lets the government confirm the records are yours.",
     True, False, False, False, False,
     "", [], None),

    (4, "We send your request",
     "Our team checks everything and sends your request to each agency.",
     False, True, True, False, False,
     "Our team is checking your form and ID. If anything is missing or hard to "
     "read, we will send it back with a note telling you exactly what to fix.\n\n"
     "Once everything is in order, we send your request to each agency you "
     "chose. <strong>You do not need to do anything.</strong> We will email you "
     "as soon as it has been sent.",
     [], None),

    (5, "Request your FBI record",
     "The one request you start yourself, because it needs your fingerprints.",
     False, False, False, False, False,
     "The FBI works differently from the other agencies. Its process is set up "
     "for you to ask for your own record, and it needs your fingerprints. So "
     "this is the one request you start yourself. It takes a few minutes "
     "online, plus one visit to have your fingerprints taken.\n\n"
     "1. <strong>Start your request</strong> on the FBI's website, using the "
     "first link below. The record is called an Identity History Summary.\n"
     "2. <strong>Pay the FBI's fee</strong> on that website. It is currently $18. "
     "It goes to the FBI and is separate from what you paid LexImmigrate.\n"
     "3. <strong>Have your fingerprints taken.</strong> The easiest way: finish "
     "your request online, then visit a U.S. Post Office that takes part. The "
     "FBI's website shows you which ones do, and the Post Office may charge "
     "its own fee. You can also mail a fingerprint card to the FBI instead.\n"
     "4. <strong>The FBI sends your record to you.</strong> Keep a copy with your "
     "other records.\n\n"
     "Mark this step complete once your fingerprints have been sent. If you "
     "get stuck, reach out through <strong>Get Help</strong>.",
     [("Start your FBI request", FBI_REQUEST_URL),
      ("FBI questions and answers", FBI_FAQ_URL)], "FBI"),

    (6, "Receive your records",
     "We deliver your records to your portal as each agency releases them.",
     False, False, False, False, False,
     "Your request has been sent. Now each agency finds your file and prepares "
     "a copy. How long that takes is up to the agency, and it varies from "
     "person to person. If you chose more than one agency, the records may "
     "arrive at different times.\n\n"
     "<strong>When your records arrive:</strong>\n\n"
     "- We upload them to your <strong>Documents</strong> page, under "
     "<strong>From our team</strong>.\n"
     "- We email you that they are ready.\n"
     "- Download the file and save it somewhere safe.\n\n"
     "<strong>Good to know:</strong> the government sometimes leaves out pages or "
     "blacks out parts of a page. That is normal. If something you expected is "
     "missing, or you do not understand what a document means, reach out "
     "through <strong>Get Help</strong>.\n\n"
     "When you have downloaded your records, mark this step complete.",
     [], None),
]

# (order, name, required, allows_multiple, description, is_form, form_url,
#  form_code, is_firm_provided)
CATEGORIES = [
    (1, "A government-issued photo ID", True, True,
     "A clear copy of one photo ID, such as your passport, driver's license, "
     "state ID, or green card. Make sure your name and photo are easy to read.",
     False, "", "", False),

    (2, "Immigration court hearing notice", False, True,
     "Only if you have a hearing coming up in immigration court: a copy of the "
     "notice for it, such as a Notice to Appear. USCIS asks for this when the "
     "records are needed for a hearing.",
     False, "", "", False),

    (3, "Photo ID of the person whose records these are", False, True,
     "Only if you are requesting records for someone else: a clear copy of "
     "that person's photo ID. That person must also be the one who signs the "
     "request form.",
     False, "", "", False),

    (10, "Completed and signed Form G-639", True, False,
     "Your filled-out and signed Form G-639, as a PDF or as clear photos of "
     "every page. Download the form from the link on this step.",
     True, G639_URL, "G-639", False),

    (20, "Your immigration records", False, True,
     "The records the government released for you. Our team uploads them here.",
     False, "", "", True),
]

FORMS = [
    # (order, group, code, name, summary, who_needs, tip, url, pdf_url)
    (1, OfficialForm.Group.MAIN, "G-639", "Freedom of Information/Privacy Act Request",
     "This form asks the government for a copy of your immigration file. It "
     "says who you are and gives permission to release your records.",
     "Everyone using this service. You fill it out and sign it, and our team "
     "sends the request for you.",
     "Sign and date it. Without your signature, USCIS will not release your "
     "records to us.",
     G639_URL, G639_URL),
]


class Command(BaseCommand):
    help = "Seed the immigration records request (FOIA): package, steps, documents, form, questions."

    def add_arguments(self, parser):
        parser.add_argument(
            "--set-prices", action="store_true",
            help="Overwrite the existing package prices with the prices in this file.",
        )

    def handle(self, *args, **options):
        # --- The flat-fee tier (shared; other flat services can reuse it) ---
        tier, _ = Tier.objects.update_or_create(
            level=Tier.Level.FLAT,
            defaults=dict(
                name="Flat Fee", tagline="One price, everything included",
                included_meetings=0,
                includes_document_review=True,      # our team checks before sending
                includes_interview_coaching=False,
                includes_representation=False,
            ),
        )

        app, created = ApplicationType.objects.update_or_create(
            code=CODE,
            defaults=dict(
                name="Immigration Records Request", order=3, is_active=True,
                description="Request a copy of a person's immigration file (FOIA).",
                slug="immigration-records",
                public_name="Immigration Records Request",
                headline="Get a copy of my immigration records",
                summary="We ask the U.S. government for a copy of your immigration "
                        "records and deliver them to your secure online portal.",
                who_for="You lost your immigration paperwork, or never had copies\n"
                        "You are not sure what is in your immigration history, such "
                        "as old applications or entries into the U.S.\n"
                        "You want to see your full file before you apply for "
                        "something else, like citizenship",
                journey_label="records request",
                main_form_code="G-639",
                main_form_name="Freedom of Information/Privacy Act Request",
                eligible_heading="We can help with that",
                not_eligible_heading="This one needs a closer look",
                result_tip="",
                has_study_resources=False,
                firm_files=True,
            ),
        )
        self.stdout.write(("Created " if created else "Updated ") + f"application type: {CODE}")

        # --- The agencies a client can choose ----------------------------------
        agencies = {}
        for order, code, name, description, is_default, price, is_addon in AGENCIES:
            agency, created = ServiceOption.objects.get_or_create(
                application_type=app, code=code,
                defaults=dict(price_cents=price),
            )
            agency.order, agency.name, agency.description = order, name, description
            agency.is_default, agency.is_addon, agency.is_active = is_default, is_addon, True
            if options["set_prices"]:
                agency.price_cents = price
            agency.save()
            agencies[code] = agency
        self.stdout.write(f"Seeded {len(AGENCIES)} agencies.")

        package, created = Package.objects.get_or_create(
            application_type=app, tier=tier,
            defaults=dict(price_cents=PRICE_CENTS,
                          all_options_price_cents=ALL_AGENCIES_PRICE_CENTS, is_active=True),
        )
        package.tagline = PACKAGE_TAGLINE
        package.features = PACKAGE_FEATURES
        if options["set_prices"]:
            package.price_cents = PRICE_CENTS
            package.all_options_price_cents = ALL_AGENCIES_PRICE_CENTS
        package.save()
        self.stdout.write(("Created " if created else "Updated ")
                          + f"package: {CODE} {tier.name} ({package.price_display})")

        for (order, title, desc, gate, firm, review_gate, needs_meeting,
             is_app, body, cards, only_for) in STEPS:
            step, created = WorkflowStepTemplate.objects.update_or_create(
                application_type=app, order=order,
                defaults=dict(title=title, description=desc,
                              is_document_gate=gate, firm_performed_for_full_service=firm,
                              requires_review_to_unlock=review_gate,
                              requires_attorney_meeting=needs_meeting,
                              is_application_step=is_app, body=body,
                              only_for_option=agencies.get(only_for)),
            )
            step.resource_cards.all().delete()
            for i, (label, url) in enumerate(cards):
                ResourceCard.objects.create(step=step, order=i, label=label, url=url)
            self.stdout.write(("Created " if created else "Updated ") + f"step {order}: {title}")

        for (order, name, required, multiple, desc, is_form, form_url, form_code,
             firm_provided) in CATEGORIES:
            DocumentCategory.objects.update_or_create(
                application_type=app, order=order,
                defaults=dict(name=name, description=desc, is_required=required,
                              allows_multiple=multiple, is_form=is_form,
                              form_url=form_url, form_code=form_code,
                              is_firm_provided=firm_provided),
            )
        self.stdout.write(f"Seeded {len(CATEGORIES)} document categories.")

        for order, group, code, name, summary, who_needs, tip, url, pdf_url in FORMS:
            OfficialForm.objects.update_or_create(
                application_type=app, code=code,
                defaults=dict(order=order, group=group, name=name, summary=summary,
                              who_needs=who_needs, tip=tip, url=url, pdf_url=pdf_url),
            )
        self.stdout.write(f"Seeded {len(FORMS)} official form.")

        self._seed_questionnaire(app)
        self.stdout.write(self.style.SUCCESS("Immigration records request is ready."))

    def _seed_questionnaire(self, app):
        questionnaire, _ = Questionnaire.objects.get_or_create(
            application_type=app, version=1, defaults={"is_active": True}
        )
        if questionnaire.questions.exists():
            self.stdout.write("Records request questions already exist. Edit them in "
                              "the admin, or delete them there first to re-seed.")
            return

        def add_q(order, text, help_text=""):
            return Question.objects.create(
                questionnaire=questionnaire, order=order, text=text,
                kind=Question.Kind.SINGLE, help_text=help_text,
            )

        def add_opt(question, label, value, order=0, *, disq=False, stop="", flag=False):
            return QuestionOption.objects.create(
                question=question, label=label, value=value, order=order,
                is_disqualifying=disq, stop_message=stop, is_flag=flag,
            )

        q1 = add_q(1, "Whose immigration records do you need?")
        add_opt(q1, "My own", "mine", 0)
        add_opt(q1, "Someone else's, and they can sign a permission form", "other", 1, flag=True)
        add_opt(q1, "Someone else's, and they cannot sign", "cannot_sign", 2, disq=True,
                stop="The government only releases a person's records with that "
                     "person's permission. Some situations, such as records for "
                     "someone who has passed away, have extra requirements. Leave "
                     "your details below and someone will follow up with you.")

        q2 = add_q(2, "Do you have an immigration court hearing coming up?")
        add_opt(q2, "No", "no", 0)
        add_opt(q2, "Yes", "yes", 1, flag=True)
        add_opt(q2, "I'm not sure", "unsure", 2, flag=True)

        q3 = add_q(3, "Do you know your A-Number?",
                   help_text="An A-Number is the 7, 8, or 9 digit number on a green "
                             "card or on notices from USCIS. It is okay if you do "
                             "not have one.")
        add_opt(q3, "Yes", "yes", 0)
        add_opt(q3, "No", "no", 1)
        add_opt(q3, "I'm not sure", "unsure", 2)

        questionnaire.is_active = True
        questionnaire.save()
        self.stdout.write(f"Seeded {questionnaire.questions.count()} questions.")
