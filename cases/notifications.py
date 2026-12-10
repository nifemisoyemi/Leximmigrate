"""
cases/notifications.py — every outbound client email the app sends, in one
place. Same design as cases/monday.py: never raises, logs failures, and the
app's behavior never depends on an email actually sending.
"""

import logging
from pathlib import Path

from django.conf import settings
from django.core.mail import send_mail
from django.template.loader import render_to_string

logger = logging.getLogger(__name__)


def _html_paragraphs(text):
    """Turn the plain-text email into simple HTML paragraphs (escaped)."""
    from django.utils.html import escape
    blocks = [b.strip() for b in text.strip().split("\n\n") if b.strip()]
    out = []
    for block in blocks:
        html = ""
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if i:
                # A long line that was only wrapped to fit the text file flows
                # on; a short line ("Amount charged: $150") keeps its own row.
                html += " " if len(lines[i - 1]) > 40 else "<br>"
            html += escape(line)
        out.append(html)
    return out


def _send(to_email, subject, template_name, context, *, button=None, attachments=None,
          unsubscribe_url=""):
    """Send one email in two forms: plain text (the .txt template, as before)
    and a branded HTML version built from the same text.

    button:      (label, path on this site), shown as a button in the HTML.
    attachments: [(file name, bytes, mime type), ...]
    Never raises: the site must keep working when an email cannot be sent."""
    if not to_email:
        return
    try:
        from django.core.mail import EmailMultiAlternatives
        text = render_to_string(f"emails/{template_name}.txt", context)
        site = settings.SITE_URL
        message = EmailMultiAlternatives(
            subject=subject, body=text, from_email=settings.DEFAULT_FROM_EMAIL, to=[to_email],
            headers={"List-Unsubscribe": f"<{unsubscribe_url}>"} if unsubscribe_url else None,
        )
        # The logo travels inside the email itself, so it shows on every
        # server (even the password-protected staging site) and offline.
        logo_src = ""
        logo_path = Path(settings.BASE_DIR) / "static" / "img" / "logo.png"
        if logo_path.exists():
            from anymail.message import attach_inline_image_file
            logo_src = "cid:" + attach_inline_image_file(message, str(logo_path))
        html = render_to_string("emails/_layout.html", {
            "subject": subject,
            "paragraphs": _html_paragraphs(text),
            "button_label": button[0] if button else "",
            "button_url": f"{site}{button[1]}" if button else "",
            "logo_src": logo_src,
            "unsubscribe_url": unsubscribe_url,
        })
        message.attach_alternative(html, "text/html")
        for name, content, mime in attachments or []:
            if content:
                message.attach(name, content, mime)
        message.send(fail_silently=False)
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
    from cases.receipts import build_receipt_pdf, receipt_number
    _send(
        payment.user.email,
        f"Your LexImmigrate receipt — {payment.package.tier.name}",
        "receipt",
        {"payment": payment, "user": payment.user},
        button=("Open my portal", "/portal/"),
        attachments=[(f"LexImmigrate-receipt-{receipt_number(payment)}.pdf",
                      build_receipt_pdf(payment), "application/pdf")],
    )


def send_case_started(case):
    _send(
        case.client.email,
        "Your LexImmigrate case is ready",
        "case_started",
        {"case": case, "user": case.client},
        button=("Go to my case", "/portal/"),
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
        button=("Open my portal", "/portal/"),
    )
    _post(case, "We received your documents",
          "Your documents are with our team for review. You do not need to do "
          "anything right now. We will tell you here as soon as the review is done.")


def send_review_passed(case, packet_ready=False):
    """One notice for "approved". When the filing packet is ready at the same
    moment, it says so here, so the client does not get two emails."""
    extra = (" Your filing packet is ready too: everything you prepared, in one "
             "place, with step-by-step filing instructions.") if packet_ready else ""
    _send(
        case.client.email,
        "Your documents have been approved",
        "review_passed",
        {"case": case, "user": case.client, "packet_ready": packet_ready},
        button=(("Open my filing packet", "/portal/packet/") if packet_ready
                else ("Go to my case", "/portal/")),
    )
    _post(case, "Your documents are approved",
          "Good news: your documents have been reviewed and approved. Your next "
          "step is now open." + extra,
          "Open your filing packet" if packet_ready else "Go to your case",
          "portal:packet" if packet_ready else "portal:dashboard")


def send_needs_revision(document):
    """Kept for older code paths: a document was marked "needs revision"."""
    notify_changes_needed(document.case)


CHANGES_SUBJECT = "Your documents need changes"


def notify_changes_needed(case):
    """Tell the client, ONCE, that some documents need changes.

    Staff often mark several documents one after another. The first mark sends
    one email and posts one portal message listing what to fix. Further marks,
    while that message is still unread, only update its list. No second email."""
    from cases.models import Document, Message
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
    try:
        unread = (Message.objects.filter(case=case, subject=CHANGES_SUBJECT, read_at__isnull=True)
                  .order_by("-created_at").first())
        if unread:
            if unread.body != body:
                unread.body = body
                unread.save(update_fields=["body"])
            return
    except Exception:
        logger.exception("Could not check messages for case %s", getattr(case, "pk", None))
    _post(case, CHANGES_SUBJECT, body, "Open my documents", "portal:documents")
    _send(
        case.client.email,
        CHANGES_SUBJECT,
        "returned_for_changes",
        {"case": case, "user": case.client, "summary": body},
        button=("Open my documents", "/portal/documents/"),
    )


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
        button=("Open my filing packet", "/portal/packet/"),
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
        button=("Go to my case", "/portal/"),
    )


def send_returned_for_changes(case):
    """Staff sent the whole set back: the same single notice."""
    notify_changes_needed(case)


# --- Notices to the firm --------------------------------------------------------
# Sent to FIRM_NOTIFICATION_EMAIL (set in .env). They use the same branded
# layout as client emails, with a button that opens the right staff page.

def _firm(subject, template_name, context, button):
    _send(getattr(settings, "FIRM_NOTIFICATION_EMAIL", ""), subject,
          template_name, context, button=button)


def notify_firm_new_lead(lead):
    _firm(f"New lead: {lead.first_name} {lead.last_name}", "firm_new_lead",
          {"lead": lead}, ("Open this lead", f"/admin/cases/lead/{lead.pk}/change/"))


def notify_firm_new_case(case):
    _firm(f"New client: {case.client.get_full_name()} bought {case.package.tier.name}",
          "firm_new_case", {"case": case}, ("Open this case", f"/staff/case/{case.pk}/"))


def notify_firm_review_ready(case):
    _firm(f"Ready for review: {case.client.get_full_name()}", "firm_review_ready",
          {"case": case}, ("Review the documents", f"/staff/case/{case.pk}/"))


def notify_firm_help_request(case, user, message):
    _firm(f"Question from {user.get_full_name() or user.email}", "firm_help_request",
          {"case": case, "user": user, "message": message},
          ("Open this case", f"/staff/case/{case.pk}/"))


def send_email_changed(user, old_email):
    """Tell the old address that the account's email changed, in case it
    was not the client who changed it."""
    _send(old_email, "Your LexImmigrate email was changed", "email_changed",
          {"user": user, "old_email": old_email})


def notify_firm_close_request(user, reason):
    _firm(f"Account closing request: {user.get_full_name() or user.email}",
          "firm_close_request", {"user": user, "reason": reason},
          ("Open this client", f"/admin/accounts/user/{user.pk}/change/"))


def send_step_reminder(case, step, unsubscribe_url):
    title = step.template.title
    _send(case.client.email, f"Your next step is waiting: {title}", "step_reminder",
          {"case": case, "step": step, "is_study": step.template.is_study_step},
          button=("Continue my case", f"/portal/step/{step.id}/"),
          unsubscribe_url=unsubscribe_url)
