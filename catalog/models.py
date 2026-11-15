"""
catalog: the generic, data-driven spine of the platform.

Everything that differs between application types (N-400 today; I-130, I-90 later)
lives here as DATA. Adding a new application type should be data entry, not code.
"""

from django.core.validators import MinValueValidator
from django.db import models


class ApplicationType(models.Model):
    """e.g. N-400 (Naturalization). Add I-130, I-90, etc. as rows later."""
    code = models.CharField(max_length=20, unique=True)      # "N-400"
    name = models.CharField(max_length=200)                  # "Naturalization"
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    order = models.PositiveIntegerField(default=0)

    # --- How this application is presented to the public ------------------
    # All plain-English text a visitor sees about this application lives here
    # as data, so adding an application never means editing a template.
    slug = models.SlugField(max_length=50, blank=True, default="")   # URL piece: "citizenship"
    public_name = models.CharField(max_length=120, blank=True)       # "U.S. Citizenship"
    headline = models.CharField(max_length=120, blank=True)          # "Become a U.S. citizen"
    summary = models.TextField(blank=True)                           # 1-2 sentences for cards
    who_for = models.TextField(blank=True, help_text="One bullet per line.")
    journey_label = models.CharField(max_length=80, blank=True)      # "citizenship journey"
    main_form_code = models.CharField(max_length=20, blank=True)     # "N-400"
    main_form_name = models.CharField(max_length=200, blank=True)    # "Application for Naturalization"
    not_eligible_heading = models.CharField(
        max_length=120, blank=True, default="You're not quite eligible yet")
    result_tip = models.TextField(
        blank=True, help_text="Optional note shown on the quiz result page.")
    # Whether the portal shows the Study Resources page (test preparation).
    has_study_resources = models.BooleanField(default=False)

    class Meta:
        ordering = ["order", "name"]

    def __str__(self):
        return f"{self.code} — {self.name}"

    @property
    def display_name(self):
        return self.public_name or self.name

    @property
    def who_for_list(self):
        return [line.strip() for line in self.who_for.splitlines() if line.strip()]


class Tier(models.Model):
    """
    The three service levels, shared across all application types. The capability
    flags are how one workflow serves all three tiers: code checks the flag, never
    the tier's name.
    """

    class Level(models.IntegerChoices):
        DIY = 1, "DIY"
        REVIEW = 2, "Attorney Review"
        ENHANCED = 3, "Enhanced"
        FULL_SERVICE = 4, "Full Service"

    level = models.IntegerField(choices=Level.choices, unique=True)
    name = models.CharField(max_length=100)
    tagline = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)

    # DIY: 60 min, no review, no representation
    # Enhanced: 120 min, review, interview coaching, no representation
    # Full Service: 120 min, review, representation + firm files on behalf
    # Attorney interaction is counted in MEETINGS now, not minutes. 0 = none.
    # Meetings are capped at 1 hour each — shown as fine print at purchase.
    included_meetings = models.PositiveIntegerField(default=0)
    meetings_note = models.CharField(max_length=100, blank=True, default="Up to 1 hour per meeting")
    includes_document_review = models.BooleanField(default=False)
    includes_interview_coaching = models.BooleanField(default=False)
    includes_representation = models.BooleanField(default=False)

    class Meta:
        ordering = ["level"]

    def __str__(self):
        return self.name


class Package(models.Model):
    """
    The purchasable thing: an ApplicationType at a Tier, with a price. Price lives
    here (not on Tier) because pricing is per application type, though the tier
    structure is shared. Money stored as integer cents.
    """
    application_type = models.ForeignKey(ApplicationType, on_delete=models.PROTECT, related_name="packages")
    tier = models.ForeignKey(Tier, on_delete=models.PROTECT, related_name="packages")

    price_cents = models.PositiveIntegerField(validators=[MinValueValidator(0)])
    currency = models.CharField(max_length=3, default="USD")
    stripe_price_id = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    installments_count = models.PositiveIntegerField(null=True, blank=True)
    installment_amount_cents = models.PositiveIntegerField(null=True, blank=True)

    # Optional wording for THIS application's package card. Left blank, the
    # card falls back to the tier's tagline and the tier-based bullet list.
    tagline = models.CharField(max_length=255, blank=True)
    features = models.TextField(blank=True, help_text="One bullet per line.")


    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["application_type", "tier"], name="unique_package")
        ]
        ordering = ["application_type", "tier"]

    @property
    def price_display(self):
        return f"${self.price_cents / 100:,.0f}"

    @property
    def display_tagline(self):
        return self.tagline or self.tier.tagline

    @property
    def feature_list(self):
        return [line.strip() for line in self.features.splitlines() if line.strip()]

    def __str__(self):
        return f"{self.application_type.code} — {self.tier.name}"


class WorkflowStepTemplate(models.Model):
    """
    The ordered steps of the guided workflow, per application type, as DATA.
    Same skeleton for all tiers. A Case gets one CaseStep per template.
    """
    application_type = models.ForeignKey(ApplicationType, on_delete=models.CASCADE, related_name="step_templates")
    order = models.PositiveIntegerField()
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)

    # Step 2 (Gather documents) is the gate: later steps stay locked until this
    # step's documents pass attorney review. Kept as data, not "step number 2".
    is_document_gate = models.BooleanField(default=False)
    firm_performed_for_full_service = models.BooleanField(default=False)

    # Option B gate: this step stays locked until attorney review passes
    # (only enforced for tiers with includes_document_review).
    requires_review_to_unlock = models.BooleanField(default=False)

    # Step only exists for tiers that include attorney interaction
    # (skipped at case creation for pure-DIY tiers).
    requires_attorney_meeting = models.BooleanField(default=False)
    # The "fill out your application" step: renders the application page 
    # (form downloads + draft uploads) instead of the generic step page. 
    is_application_step = models.BooleanField(default=False)

    body = models.TextField(
        blank=True,
        help_text="Long-form guidance for the step detail page. Supports "
                   "Django template tags referencing `case` (e.g. "
                   "{% if case.package.tier.includes_representation %}).",
    )

    class Meta:
        ordering = ["application_type", "order"]
        constraints = [
            models.UniqueConstraint(fields=["application_type", "order"], name="unique_step_order")
        ]

    def __str__(self):
        return f"{self.application_type.code} · {self.order}. {self.title}"


class DocumentCategory(models.Model):
    """A required category of documents for an application type (defined by the firm)."""
    application_type = models.ForeignKey(ApplicationType, on_delete=models.CASCADE, related_name="document_categories")
    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    is_required = models.BooleanField(default=True)
    allows_multiple = models.BooleanField(default=True)
    # Form categories live on the Application step, not the Documents page. 
    is_form = models.BooleanField(default=False) 
    form_url = models.URLField(blank=True) # official download link
    form_code = models.CharField(max_length=20, blank=True) # "N-400"
    order = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["application_type", "order"]
        verbose_name_plural = "document categories"

    def __str__(self):
        return f"{self.application_type.code} · {self.name}"


# --- Questionnaire (attorney-authored, version-controlled) -------------------
class Questionnaire(models.Model):
    application_type = models.ForeignKey(ApplicationType, on_delete=models.CASCADE, related_name="questionnaires")
    version = models.PositiveIntegerField(default=1)
    is_active = models.BooleanField(default=False)   # exactly one active per type
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["application_type", "version"], name="unique_questionnaire_version")
        ]
        ordering = ["application_type", "-version"]

    def __str__(self):
        return f"{self.application_type.code} questionnaire v{self.version}"


class Question(models.Model):
    class Kind(models.TextChoices):
        SINGLE = "single", "Single choice"
        MULTI = "multi", "Multiple choice"
        BOOLEAN = "boolean", "Yes / No"
        TEXT = "text", "Short text"

    questionnaire = models.ForeignKey(Questionnaire, on_delete=models.CASCADE, related_name="questions")
    order = models.PositiveIntegerField()
    text = models.TextField()
    help_text = models.TextField(blank=True)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.SINGLE)

    class Meta:
        ordering = ["questionnaire", "order"]

    def __str__(self):
        return f"Q{self.order}: {self.text[:60]}"


class QuestionOption(models.Model):
    """
    An answer option carrying the branching/eligibility logic:
      - is_disqualifying: choosing this flags the lead as likely NOT eligible.
      - skip_to: jump to a later question (simple branching). Null = next in order.
    Phase-1-simple; can grow into a rules table later without touching the rest.
    """
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="options")
    label = models.CharField(max_length=255)
    value = models.CharField(max_length=100)
    order = models.PositiveIntegerField(default=0)
    is_disqualifying = models.BooleanField(default=False)
    stop_message = models.TextField(
        blank=True,
        help_text="Shown to the visitor when this disqualifying answer ends the quiz.",
    )
    skip_to = models.ForeignKey("Question", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_flag = models.BooleanField(default=False)
    flag_strength = models.PositiveSmallIntegerField(default=1)
    recommends_tier = models.ForeignKey(Tier, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["question", "order"]

    def __str__(self):
        return self.label


# ============================================================================
# ADD to catalog/models.py — a new small model, ResourceCard, placed anywhere
# after WorkflowStepTemplate is defined (order in the file doesn't matter for
# FKs, but keeping it near WorkflowStepTemplate is tidiest).
# ============================================================================

class ResourceCard(models.Model):
    """
    An external link card shown on a step-detail page (e.g. 'Check your case
    status' -> egov.uscis.gov). Kept as data so links can be fixed without a
    deploy if USCIS reshuffles a URL.
    """
    step = models.ForeignKey(
        WorkflowStepTemplate, on_delete=models.CASCADE, related_name="resource_cards"
    )
    order = models.PositiveIntegerField(default=0)
    label = models.CharField(max_length=200)   # "Check your case status"
    url = models.URLField()

    class Meta:
        ordering = ["step", "order"]

    def __str__(self):
        return f"{self.step} -> {self.label}"

class OfficialForm(models.Model):
    """
    One official government form in the portal's Forms library (e.g. N-400,
    I-912). Kept as data so a new application type (I-90, FOIA...) gets its own
    forms list without new code, and so a link can be fixed in the admin
    without a deploy.

    We link to the form's official USCIS page instead of hosting the PDF:
    USCIS replaces form editions and rejects outdated ones, so the client must
    always download the current one from the source.
    """

    class Group(models.TextChoices):
        MAIN = "main", "The form everyone files"
        SITUATIONAL = "situational", "Only if it applies to you"
        PAPER = "paper", "Only if you file by mail"
        AFTER = "after", "After you file"

    application_type = models.ForeignKey(
        ApplicationType, on_delete=models.CASCADE, related_name="official_forms"
    )
    group = models.CharField(max_length=20, choices=Group.choices, default=Group.SITUATIONAL)
    order = models.PositiveIntegerField(default=0)
    code = models.CharField(max_length=20)          # "N-400"
    name = models.CharField(max_length=200)         # official title
    summary = models.TextField()                    # what it is, in plain English
    who_needs = models.TextField()                  # who needs it, in plain English
    tip = models.TextField(blank=True)              # one practical thing to know
    url = models.URLField()                         # official page for the form
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["application_type", "order"]
        constraints = [
            models.UniqueConstraint(
                fields=["application_type", "code"], name="unique_form_per_application"
            )
        ]

    def __str__(self):
        return f"{self.code} — {self.name}"
