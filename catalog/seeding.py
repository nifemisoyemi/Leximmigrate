"""
Shared code for the "one command per application" seed files (DACA renewal,
I-765 work permit). Each seed file is only DATA: the application, its
packages, steps, document checklist and forms. This module writes that data
to the database the same way for every application.

(The older seed_i90 and seed_foia commands predate this helper and do the
same work inline.)
"""

from catalog.models import (
    ApplicationType, DocumentCategory, OfficialForm, Package, ResourceCard,
    Tier, WorkflowStepTemplate,
)


def add_price_argument(parser):
    parser.add_argument(
        "--set-prices", action="store_true",
        help="Overwrite existing package prices with the prices in this file.",
    )


def seed_application(command, options, *, code, application, packages, steps,
                     categories, forms):
    """Create or update one application from plain data. Returns
    (application, tiers by level), or (None, None) if the tiers are missing.

    packages:   {tier level: (price_cents, regular_price_cents or None,
                              is_recommended, tagline, features)}
    steps:      [(order, title, description, is_document_gate,
                  firm_performed_for_full_service, requires_review_to_unlock,
                  requires_attorney_meeting, is_application_step, body,
                  [(link label, url), ...])]
    categories: [(order, name, required, allows_multiple, description,
                  is_form, form_url, form_code)]
    forms:      [(order, group, code, name, summary, who_needs, tip, url, pdf_url)]

    Prices (and the regular price) are only written when a package is first
    created, unless --set-prices is passed, so a price changed in the admin
    is never overwritten by accident.
    """
    out = command.stdout.write
    tiers = {t.level: t for t in Tier.objects.all()}
    if not tiers:
        command.stderr.write("No tiers found. Run seed_catalog first.")
        return None, None

    app, created = ApplicationType.objects.update_or_create(code=code, defaults=application)
    out(("Created " if created else "Updated ") + f"application type: {code}")

    for level, (price, regular, recommended, tagline, features) in packages.items():
        package, created = Package.objects.get_or_create(
            application_type=app, tier=tiers[level],
            defaults=dict(price_cents=price, regular_price_cents=regular, is_active=True),
        )
        package.tagline = tagline
        package.features = features
        package.is_recommended = recommended
        if options["set_prices"]:
            package.price_cents = price
            package.regular_price_cents = regular
        package.save()
        out(("Created " if created else "Updated ")
            + f"package: {code} {tiers[level].name} ({package.price_display})")

    for (order, title, desc, gate, firm, review_gate, needs_meeting,
         is_app, body, cards) in steps:
        step, created = WorkflowStepTemplate.objects.update_or_create(
            application_type=app, order=order,
            defaults=dict(title=title, description=desc, is_document_gate=gate,
                          firm_performed_for_full_service=firm,
                          requires_review_to_unlock=review_gate,
                          requires_attorney_meeting=needs_meeting,
                          is_application_step=is_app, body=body),
        )
        step.resource_cards.all().delete()
        for i, (label, url) in enumerate(cards):
            ResourceCard.objects.create(step=step, order=i, label=label, url=url)
        out(("Created " if created else "Updated ") + f"step {order}: {title}")

    for order, name, required, multiple, desc, is_form, form_url, form_code in categories:
        DocumentCategory.objects.update_or_create(
            application_type=app, order=order,
            defaults=dict(name=name, description=desc, is_required=required,
                          allows_multiple=multiple, is_form=is_form,
                          form_url=form_url, form_code=form_code),
        )
    out(f"Seeded {len(categories)} document categories.")

    for order, group, fcode, name, summary, who_needs, tip, url, pdf_url in forms:
        OfficialForm.objects.update_or_create(
            application_type=app, code=fcode,
            defaults=dict(order=order, group=group, name=name, summary=summary,
                          who_needs=who_needs, tip=tip, url=url, pdf_url=pdf_url),
        )
    out(f"Seeded {len(forms)} official forms.")
    return app, tiers


# Forms that are the same for every application filed with USCIS by mail,
# plus the change-of-address notice. `start` is the first order number.
def paper_and_after_forms(start):
    G = OfficialForm.Group
    return [
        (start, G.PAPER, "G-1450", "Authorization for Credit Card Transactions",
         "Lets you pay the filing fee by credit card when you mail your application.",
         "Only people filing on paper who want to pay by card. The card must be "
         "from a U.S. bank.",
         "Put it on top of your application. If you file online, you pay inside "
         "your USCIS account and do not need this form.",
         "https://www.uscis.gov/g-1450",
         "https://www.uscis.gov/sites/default/files/document/forms/g-1450.pdf"),
        (start + 1, G.PAPER, "G-1650", "Authorization for ACH Transactions",
         "Lets you pay the filing fee straight from a U.S. bank account when you "
         "mail your application.",
         "Only people filing on paper who want to pay from their bank account "
         "instead of a card.",
         "If you file online, you pay inside your USCIS account and do not need "
         "this form.",
         "https://www.uscis.gov/g-1650",
         "https://www.uscis.gov/sites/default/files/document/forms/g-1650.pdf"),
        (start + 2, G.PAPER, "G-1145", "e-Notification of Application/Petition Acceptance",
         "Asks USCIS to send you a text message or email when they receive your "
         "mailed application.",
         "Optional. Helpful for anyone filing on paper who wants to know the "
         "application arrived.",
         "Clip it to the front of the first page of your application.",
         "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf",
         "https://www.uscis.gov/sites/default/files/document/forms/g-1145.pdf"),
        (start + 3, G.AFTER, "AR-11", "Change of Address",
         "Tells USCIS your new address after you move.",
         "Anyone who moves while their application is waiting.",
         "Do this as soon as you move. Notices and cards are mailed to the address "
         "USCIS has for you. The fastest way is to change your address online.",
         "https://www.uscis.gov/addresschange",
         ""),
    ]


class QuestionBuilder:
    """Small helper to write an application's eligibility questions. Only
    seeds when the questionnaire has no questions yet, because existing leads
    point at its questions."""

    def __init__(self, command, app, tiers):
        from catalog.models import Questionnaire
        self.command, self.tiers = command, tiers
        self.questionnaire, _ = Questionnaire.objects.get_or_create(
            application_type=app, version=1, defaults={"is_active": True}
        )
        self.code = app.code
        self.empty = not self.questionnaire.questions.exists()
        if not self.empty:
            command.stdout.write(f"{self.code} questions already exist. Edit them in the "
                                 "admin, or delete them there first to re-seed.")

    def question(self, order, text, boolean=False, help_text=""):
        from catalog.models import Question
        kind = Question.Kind.BOOLEAN if boolean else Question.Kind.SINGLE
        return Question.objects.create(questionnaire=self.questionnaire, order=order,
                                       text=text, kind=kind, help_text=help_text)

    def option(self, question, label, value, order=0, *, stop="", flag=0, tier=None):
        """stop = message that ends the quiz; flag = 0 (none) to 3 (strongest
        push toward attorney help); tier = the package level this answer asks for."""
        from catalog.models import QuestionOption
        return QuestionOption.objects.create(
            question=question, label=label, value=value, order=order,
            is_disqualifying=bool(stop), stop_message=stop,
            is_flag=bool(flag), flag_strength=flag or 1,
            recommends_tier=self.tiers.get(tier) if tier else None,
        )

    def finish(self):
        self.questionnaire.is_active = True
        self.questionnaire.save()
        self.command.stdout.write(
            f"Seeded {self.questionnaire.questions.count()} eligibility questions.")
