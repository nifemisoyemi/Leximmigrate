"""
cases/services.py — the document-review state machine (Option B).

One place owns every transition, used by both the portal (client side) and the
admin (staff side), so the rules can't drift apart:

  gathering --submit (tiers 2-4)--> pending_review --pass--> active
      ^                                   |
      |<---------- withdraw / return -----|
  gathering --self-certify (DIY)--------------------> active

While pending_review the client keeps progressing (Option B), but any step
template flagged requires_review_to_unlock stays locked until `active`.
"""

from django.utils import timezone
from .models import Case, CaseStep, Document
from cases.notifications import (
    send_documents_submitted, send_packet_ready, send_review_passed, send_step_completed,
)

def _step(case, *, gate=False, order=None):
    qs = case.steps.select_related("template")
    if gate:
        return qs.filter(template__is_document_gate=True).first()
    return qs.filter(template__order=order).first()


def _unlock_next_after(case, case_step):
    nxt = (
        case.steps.select_related("template")
        .filter(template__order__gt=case_step.template.order)
        .order_by("template__order")
        .first()
    )
    if not nxt:
        return
    blocked = (
        nxt.template.requires_review_to_unlock
        and case.package.tier.includes_document_review
        and case.status != Case.Status.ACTIVE
    )
    if nxt.status == CaseStep.Status.LOCKED and not blocked:
        nxt.status = CaseStep.Status.AVAILABLE
        nxt.save(update_fields=["status"])
    case.current_step = nxt.template
    case.save(update_fields=["current_step"])


def submit_for_review(case):
    """Tiers 2-4: client says the checklist is complete. Freeze uploads, queue
    for the attorney, and let the client keep moving (Option B)."""
    if case.status != Case.Status.GATHERING:
        return
    case.status = Case.Status.PENDING_REVIEW
    case.documents_submitted_at = timezone.now()
    case.save(update_fields=["status", "documents_submitted_at"])
    case.documents.filter(status=Document.Status.UPLOADED).update(
        status=Document.Status.UNDER_REVIEW
    )
    gate = _step(case, gate=True)
    if gate:
        gate.status = CaseStep.Status.IN_PROGRESS
        gate.save(update_fields=["status"])
        _unlock_next_after(case, gate)
    send_documents_submitted(case)
    from cases.notifications import notify_firm_review_ready
    notify_firm_review_ready(case)


def withdraw_review(case):
    """Client pulls the submission back to fix something — allowed only while
    still pending (no attorney decision recorded yet)."""
    if case.status != Case.Status.PENDING_REVIEW:
        return
    case.status = Case.Status.GATHERING
    case.documents_submitted_at = None
    case.save(update_fields=["status", "documents_submitted_at"])
    case.documents.filter(status=Document.Status.UNDER_REVIEW).update(
        status=Document.Status.UPLOADED
    )
    gate = _step(case, gate=True)
    if gate:
        gate.status = CaseStep.Status.AVAILABLE
        gate.save(update_fields=["status"])


def self_certify(case):
    """DIY only: the client certifies their own checklist. Fully automated —
    no staff involvement, per the firm's design."""
    if case.status != Case.Status.GATHERING:
        return
    case.status = Case.Status.ACTIVE
    case.save(update_fields=["status"])
    gate = _step(case, gate=True)
    if gate:
        gate.status = CaseStep.Status.COMPLETE
        gate.completed_at = timezone.now()
        gate.save(update_fields=["status", "completed_at"])
        _unlock_next_after(case, gate)
    if packet_ready(case):
        send_packet_ready(case)


def pass_review(case, reviewer=None):
    """Staff: the attorney approves the document set. Opens the review-gated
    step(s) and completes the gate."""
    if case.status not in (Case.Status.PENDING_REVIEW, Case.Status.GATHERING):
        return
    now = timezone.now()
    case.documents.filter(status=Document.Status.UNDER_REVIEW).update(
        status=Document.Status.APPROVED, reviewed_by=reviewer, reviewed_at=now
    )
    case.status = Case.Status.ACTIVE
    case.save(update_fields=["status"])
    gate = _step(case, gate=True)
    if gate and gate.status != CaseStep.Status.COMPLETE:
        gate.status = CaseStep.Status.COMPLETE
        gate.completed_at = now
        gate.save(update_fields=["status", "completed_at"])
    # Unlock any review-gated step whose predecessor is already complete.
    steps = list(case.steps.select_related("template").order_by("template__order"))
    for i, s in enumerate(steps):
        if s.status == CaseStep.Status.LOCKED and s.template.requires_review_to_unlock:
            prev_done = i == 0 or steps[i - 1].status == CaseStep.Status.COMPLETE
            if prev_done:
                s.status = CaseStep.Status.AVAILABLE
                s.save(update_fields=["status"])
            break
    # One notice, not two: "approved" also says the filing packet is ready.
    send_review_passed(case, packet_ready=packet_ready(case))


def return_for_changes(case):
    """Staff: send the set back to the client (after marking individual
    documents needs-revision with notes). Unfreezes the checklist."""
    if case.status != Case.Status.PENDING_REVIEW:
        return
    case.status = Case.Status.GATHERING
    case.save(update_fields=["status"])
    gate = _step(case, gate=True)
    if gate:
        gate.status = CaseStep.Status.AVAILABLE
        gate.save(update_fields=["status"])
    from cases.notifications import send_returned_for_changes
    send_returned_for_changes(case)

def reopen_self_certified(case):
    """Non-review tiers only: un-certify so the client can edit documents again.
    (Review tiers use withdraw_review before the attorney acts; after approval
    the set stays locked — that's intentional.)"""
    if case.package.tier.includes_document_review:
        return
    if case.status != Case.Status.ACTIVE:
        return
    case.status = Case.Status.GATHERING
    case.save(update_fields=["status"])
    gate = _step(case, gate=True)
    if gate:
        gate.status = CaseStep.Status.AVAILABLE
        gate.completed_at = None
        gate.save(update_fields=["status", "completed_at"])
 
 
def packet_ready(case):
    """The filing packet exists once the document gate is complete:
    self-certified (DIY) or attorney-approved (review tiers)."""
    if case.application_type.firm_files:
        return False        # the firm files; there is nothing for the client to send
    if case.status != Case.Status.ACTIVE:
        return False
    gate = _step(case, gate=True)
    return bool(gate and gate.status == CaseStep.Status.COMPLETE)


def is_firm_step(case, case_step):
    """True when the firm, not the client, performs this step for this case:
    the step is marked firm-performed AND either the package includes
    representation or the firm files for every package of this application."""
    return bool(
        case_step.template.firm_performed_for_full_service
        and (case.package.tier.includes_representation or case.application_type.firm_files)
    )


def complete_firm_step(case):
    """Staff: mark the firm-performed step that is currently open as done
    (for example "We file your request" once it has been filed), open the next
    step, and tell the client. Returns the completed step, or None if no
    firm-performed step is open right now."""
    open_statuses = (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS)
    for case_step in case.steps.select_related("template").order_by("template__order"):
        if case_step.status in open_statuses and is_firm_step(case, case_step):
            case_step.status = CaseStep.Status.COMPLETE
            case_step.completed_at = timezone.now()
            case_step.save(update_fields=["status", "completed_at"])
            _unlock_next_after(case, case_step)
            send_step_completed(case, case_step)
            return case_step
    return None
 
 
def client_can_edit_documents(case):
    """Who may add/remove/re-toggle documents right now."""
    if case.status == Case.Status.GATHERING:
        return True
    # Self-serve tiers keep editing rights after certifying (no attorney to invalidate).
    return case.status == Case.Status.ACTIVE and not case.package.tier.includes_document_review


# --- Upgrading to a higher package ---------------------------------------------

def _filing_done(case):
    """True once the client's application has been filed (the review-gated
    "File" step is complete). After that there is nothing left to upgrade."""
    return case.steps.filter(
        template__requires_review_to_unlock=True, status=CaseStep.Status.COMPLETE,
    ).exists()


def upgrade_options(case):
    """The higher packages this client can move up to, each with the amount
    to pay: the difference between the two packages' current prices.
    Returns a list of (package, difference in cents), lowest first."""
    from catalog.models import Package
    app = case.application_type
    if app.firm_files or case.options.exists() or _filing_done(case):
        return []
    current = case.package
    higher = (Package.objects
              .filter(application_type=app, is_active=True,
                      tier__level__gt=current.tier.level)
              .select_related("tier").order_by("tier__level"))
    return [(p, p.price_cents - current.price_cents) for p in higher
            if p.price_cents > current.price_cents]


def apply_upgrade(case, new_package):
    """Move a case up to a higher package after the difference has been paid.

    * The case gets the steps the new package adds (the attorney meeting),
      opened only if the step before them is already complete.
    * Moving from a package without attorney review to one with it: anything
      the client certified on their own goes back to "gathering", and the
      File step is locked again, so an attorney reviews before filing.
    Nothing the client uploaded or completed is removed."""
    from catalog.models import WorkflowStepTemplate
    old_tier, new_tier = case.package.tier, new_package.tier
    case.package = new_package
    case.save(update_fields=["package"])

    gains_review = new_tier.includes_document_review and not old_tier.includes_document_review
    if gains_review:
        if case.status == Case.Status.ACTIVE:
            case.status = Case.Status.GATHERING
            case.save(update_fields=["status"])
            gate = _step(case, gate=True)
            if gate:
                gate.status = CaseStep.Status.AVAILABLE
                gate.completed_at = None
                gate.save(update_fields=["status", "completed_at"])
        case.steps.filter(
            template__requires_review_to_unlock=True,
            status__in=(CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS),
        ).update(status=CaseStep.Status.LOCKED)

    # Steps the new package includes that this case does not have yet.
    templates = WorkflowStepTemplate.objects.filter(
        application_type=case.application_type).order_by("order")
    if new_tier.included_meetings == 0 and not new_tier.includes_representation:
        templates = templates.filter(requires_attorney_meeting=False)
    chosen = set(case.options.values_list("id", flat=True))
    have = set(case.steps.values_list("template_id", flat=True))
    for template in templates:
        if template.id in have:
            continue
        if template.only_for_option_id and template.only_for_option_id not in chosen:
            continue
        previous = (case.steps.filter(template__order__lt=template.order)
                    .order_by("-template__order").first())
        ready = previous is None or previous.status == CaseStep.Status.COMPLETE
        CaseStep.objects.create(
            case=case, template=template,
            status=CaseStep.Status.AVAILABLE if ready else CaseStep.Status.LOCKED,
        )
    from cases.notifications import send_upgraded
    send_upgraded(case)

