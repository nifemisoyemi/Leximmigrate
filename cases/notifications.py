"""
cases/notifications.py — every outbound client email the app sends, in one
place. Same design as cases/monday.py: never raises, logs failures, and the
app's behavior never depends on an email actually sending.
"""

import logging

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)


def _send(to_email, subject, template_name, context):
    if not to_email:
        return
    try:
        body = render_to_string(f"emails/{template_name}.txt", context)
        send_mail(
            subject=subject,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[to_email],
            fail_silently=False,
        )
    except Exception:
        logger.exception("Email failed to send: %s to %s", template_name, to_email)


def _post(case, subject, body, action_label="", action_url_name=""):
    """Put a case update in the client's Messages page. Like _send, it never
    raises: a problem here must not break the action that triggered it."""
    try:
        from django.urls import reverse
        from cases.models import Message
        Message.objects.create(
            case=case, kind=Message.Kind.UPDATE, subject=subject, body=body,
            action_label=action_label,
            action_url=reverse(action_url_name) if action_url_name else "",
        )
    except Exception:
        logger.exception("Could not post message %r for case %s", subject, getattr(case, "pk", None))


def send_receipt(payment):
    _send(
        payment.user.email,
        f"Your LexImmigrate receipt — {payment.package.tier.name}",
        "receipt",
        {"payment": payment, "user": payment.user},
    )


def send_case_started(case):
    _send(
        case.client.email,
        "Your LexImmigrate case is ready",
        "case_started",
        {"case": case, "user": case.client},
    )
    _post(case, "Welcome. Your case is ready",
          "Your portal is set up. Start with step 1, and follow the steps in order. "
          "Updates about your case will appear here.",
          "Go to your case", "portal:dashboard")


def send_documents_submitted(case):
    _send(
        case.client.email,
        "We've received your documents for review",
        "documents_submitted",
        {"case": case, "user": case.client},
    )
    _post(case, "We received your documents",
          "Your documents are with our team for review. You do not need to do "
          "anything right now. We will tell you here as soon as the review is done.")


def send_review_passed(case):
    _send(
        case.client.email,
        "Your documents have been approved",
        "review_passed",
        {"case": case, "user": case.client},
    )
    _post(case, "Your documents are approved",
          "Good news: your documents have been reviewed and approved. Your next "
          "step is now open.",
          "Go to your case", "portal:dashboard")


def send_needs_revision(document):
    _send(
        document.case.client.email,
        "A document needs your attention",
        "needs_revision",
        {"document": document, "case": document.case, "user": document.case.client},
    )
    note = f' Note from your attorney: "{document.review_note}"' if document.review_note else ""
    _post(document.case, "A document needs your attention",
          f"Please replace this file: {document.original_filename} "
          f"(under “{document.category.name}”).{note}",
          "Fix it now",
          "portal:application" if document.category.is_form else "portal:documents")


def send_help_request_received(user, message):
    _send(
        user.email,
        "We've got your message",
        "help_received",
        {"user": user, "message": message},
    )

def send_packet_ready(case):
    _send(
        case.client.email,
        "Your filing packet is ready",
        "packet_ready",
        {"case": case, "user": case.client},
    )
    _post(case, "Your filing packet is ready",
          "Everything you prepared is now in one place, with step-by-step "
          "instructions for filing.",
          "Open your filing packet", "portal:packet")


def send_step_completed(case, case_step):
    """The firm finished a step it performs for the client (e.g. filed the request)."""
    _send(
        case.client.email,
        f"Update on your case: {case_step.template.title}",
        "step_completed",
        {"case": case, "step": case_step, "user": case.client},
    )
    _post(case, f"Done: {case_step.template.title}",
          "Our team has completed this step of your case. Your next step is now open.",
          "Go to your case", "portal:dashboard")


def send_records_ready(document):
    """The firm uploaded a file for the client to download."""
    _send(
        document.case.client.email,
        "A new file is ready in your portal",
        "records_ready",
        {"document": document, "case": document.case, "user": document.case.client},
    )
    _post(document.case, "A new file from our team is ready",
          f"We added a file for you: {document.original_filename} "
          f"(“{document.category.name}”). You can view and download it now.",
          "Open My Documents", "portal:my_documents")


def send_attorney_message(message):
    """Someone at the firm wrote the client a message (from the admin). The
    message itself lives in the portal; the email only says it is there."""
    _send(
        message.case.client.email,
        "You have a new message from your attorney",
        "message_new",
        {"message": message, "case": message.case, "user": message.case.client},
    )


def send_upgraded(case):
    tier = case.package.tier
    lines = [f"Your package is now {tier.name}. Everything you already uploaded and "
             "completed is still here."]
    if tier.includes_representation:
        lines.append("Your attorney now prepares and files your application for you.")
    elif tier.includes_document_review:
        lines.append("A licensed attorney will review your forms and documents before "
                     "you file. When your checklist is complete, submit it for review.")
    _post(case, f"Your package was upgraded to {tier.name}", " ".join(lines),
          "Go to your case", "portal:dashboard")
    _send(
        case.client.email,
        f"Your LexImmigrate package was upgraded to {tier.name}",
        "upgraded",
        {"case": case, "user": case.client, "summary": " ".join(lines)},
    )


def send_returned_for_changes(case):
    """Staff sent the whole set back. One summary, listing what to fix."""
    from cases.models import Document
    to_fix = list(case.documents.filter(status=Document.Status.NEEDS_REVISION)
                  .select_related("category"))
    if to_fix:
        listed = "; ".join(
            f"{d.original_filename} (under “{d.category.name}”)"
            + (f": {d.review_note}" if d.review_note else "")
            for d in to_fix)
        body = ("Your attorney reviewed your documents and some need changes before "
                f"you can continue. Please replace: {listed}. Then submit again.")
    else:
        body = ("Your attorney reviewed your documents and they need changes before "
                "you can continue. Your checklist is open again. Make the changes, "
                "then submit again.")
    _post(case, "Your documents need changes", body, "Open my documents", "portal:documents")
    _send(
        case.client.email,
        "Your documents need changes",
        "returned_for_changes",
        {"case": case, "user": case.client, "summary": body},
    )

