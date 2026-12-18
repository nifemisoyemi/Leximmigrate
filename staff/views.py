"""
staff: the firm's review screen. One place for attorneys and staff to see
which cases need them, open a client's documents, approve them or send them
back with notes, mark the firm's own steps done, add a file for the client,
and write the client a message. No Django admin needed for daily work.

Who can use it: accounts marked "Staff status" in the admin. Everyone else
gets "page not found".

It changes nothing about HOW things work: every button calls the same
functions in cases/services.py and cases/notifications.py that the admin
actions call, so clients are told in exactly the same way.
"""

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from cases import services
from cases.models import Case, CaseStep, Document, Message
from cases.notifications import (
    notify_changes_needed, send_attorney_message, send_records_ready,
)

OPEN_STEP = (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS)


def staff_page(view):
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise Http404()
        return view(request, *args, **kwargs)
    return wrapped


def _cases():
    return (Case.objects
            .select_related("client", "package__tier", "application_type")
            .annotate(doc_count=Count("documents", distinct=True)))


def _open_firm_step(case):
    """The step our team has to do right now for this case, if any."""
    for step in case.steps.select_related("template").order_by("template__order"):
        if step.status in OPEN_STEP and services.is_firm_step(case, step):
            return step
    return None


@staff_page
def queue(request):
    query = request.GET.get("q", "").strip()
    to_review = list(_cases().filter(status=Case.Status.PENDING_REVIEW)
                     .order_by("documents_submitted_at", "created_at"))

    our_turn = []
    candidates = (_cases().filter(steps__status__in=OPEN_STEP,
                                  steps__template__firm_performed_for_full_service=True)
                  .exclude(status=Case.Status.PENDING_REVIEW).distinct())
    for case in candidates:
        step = _open_firm_step(case)
        if step:
            case.firm_step = step
            our_turn.append(case)

    with_client = list(_cases().filter(
        status=Case.Status.GATHERING,
        documents__status=Document.Status.NEEDS_REVISION).distinct())

    from cases.models import HelpRequest
    questions = list(HelpRequest.objects.filter(answered_at__isnull=True)
                     .select_related("case__client", "case__application_type")
                     .order_by("created_at"))

    everyone = _cases().order_by("-created_at")
    if query:
        everyone = everyone.filter(
            Q(client__first_name__icontains=query) | Q(client__last_name__icontains=query)
            | Q(client__email__icontains=query))
    return render(request, "staff/queue.html", {
        "to_review": to_review, "our_turn": our_turn, "with_client": with_client,
        "questions": questions,
        "everyone": everyone[:60], "query": query,
        "total": Case.objects.count(),
    })


@staff_page
def case_detail(request, case_id):
    case = get_object_or_404(_cases(), id=case_id)

    if request.method == "POST":
        action = request.POST.get("action", "")
        handler = {
            "approve": _approve, "send_back": _send_back, "firm_done": _firm_done,
            "message": _message, "upload": _upload, "answered": _answered,
        }.get(action)
        if handler:
            handler(request, case)
        return redirect("staff:case", case.id)

    documents = list(case.documents.select_related("category")
                     .order_by("category__is_form", "category__order", "uploaded_at"))
    client_docs = [d for d in documents if not d.category.is_firm_provided]
    groups = []
    for doc in client_docs:
        if not groups or groups[-1]["category"] != doc.category:
            groups.append({"category": doc.category, "docs": []})
        groups[-1]["docs"].append(doc)
    groups.sort(key=lambda g: (not g["category"].is_form, g["category"].order))

    return render(request, "staff/case.html", {
        "case": case,
        "groups": groups,
        "firm_docs": [d for d in documents if d.category.is_firm_provided],
        "firm_categories": case.application_type.document_categories.filter(is_firm_provided=True),
        "steps": case.steps.select_related("template").order_by("template__order"),
        "firm_step": _open_firm_step(case),
        "in_review": case.status == Case.Status.PENDING_REVIEW,
        "reviews": case.package.tier.includes_document_review or case.application_type.firm_files,
        "recent_messages": case.messages.order_by("-created_at")[:6],
        "questions": case.help_requests.all()[:10],
    })


# --- actions -----------------------------------------------------------------

def _decisions(request, case):
    """Read the Approve / Needs changes choice and the note for each document."""
    out = []
    for doc in case.documents.filter(category__is_firm_provided=False):
        choice = request.POST.get(f"decision_{doc.id}", "")
        note = request.POST.get(f"note_{doc.id}", "").strip()
        out.append((doc, choice, note))
    return out


def _approve(request, case):
    """Approve the whole set and open the client's next step."""
    if case.status != Case.Status.PENDING_REVIEW:
        messages.error(request, "This case is not waiting for review.")
        return
    now = timezone.now()
    for doc, choice, note in _decisions(request, case):
        if choice == "change":
            messages.error(request, "Some documents are marked “Needs changes”. Send the "
                                    "case back, or switch them to Approve first.")
            return
    case.documents.filter(category__is_firm_provided=False).exclude(
        status=Document.Status.APPROVED).update(
        status=Document.Status.APPROVED, reviewed_by=request.user, reviewed_at=now)
    services.pass_review(case, reviewer=request.user)
    messages.success(request, f"Approved. {case.client.first_name} has been told and their "
                              "next step is open.")


def _send_back(request, case):
    """Mark what needs changes (with notes), reopen the client's checklist,
    and tell the client once."""
    now = timezone.now()
    marked = 0
    for doc, choice, note in _decisions(request, case):
        if choice == "change":
            if not note:
                messages.error(request, f"Add a note for “{doc.original_filename}” so the "
                                        "client knows what to fix. Nothing was sent.")
                return
            marked += 1
    if not marked:
        messages.error(request, "Mark at least one document “Needs changes” to send the case back.")
        return
    for doc, choice, note in _decisions(request, case):
        if choice == "change":
            doc.status, doc.review_note = Document.Status.NEEDS_REVISION, note
        elif choice == "approve":
            doc.status, doc.review_note = Document.Status.APPROVED, ""
        else:
            continue
        doc.reviewed_by, doc.reviewed_at = request.user, now
        doc.save(update_fields=["status", "review_note", "reviewed_by", "reviewed_at"])
    if case.status == Case.Status.PENDING_REVIEW:
        services.return_for_changes(case)          # reopens the checklist and notifies
    else:
        notify_changes_needed(case)
    messages.success(request, f"Sent back. {case.client.first_name} got one email listing "
                              f"the {marked} document{'s' if marked != 1 else ''} to fix.")


def _firm_done(request, case):
    step = services.complete_firm_step(case)
    if step:
        messages.success(request, f"“{step.template.title}” marked done. The client has been told.")
    else:
        messages.error(request, "There is no step waiting on our team for this case.")


def _message(request, case):
    subject = request.POST.get("subject", "").strip()
    body = request.POST.get("body", "").strip()
    if not subject or not body:
        messages.error(request, "A message needs a subject and some text.")
        return
    message = Message.objects.create(case=case, kind=Message.Kind.ATTORNEY, subject=subject[:200],
                                     body=body, sender=request.user)
    # A reply answers the client's open questions; remember which ones, so the
    # client sees it as a reply to what they wrote.
    open_questions = list(case.help_requests.filter(answered_at__isnull=True))
    if open_questions:
        message.replies_to.set(open_questions)
    send_attorney_message(message)
    case.help_requests.filter(id__in=[q.id for q in open_questions]).update(
        answered_at=timezone.now(), answered_by=request.user)
    messages.success(request, "Message sent. It is in the client's portal, and they were emailed.")


def _answered(request, case):
    """Close a client question without sending a message (answered by phone
    or email, for example)."""
    case.help_requests.filter(id=request.POST.get("question"), answered_at__isnull=True).update(
        answered_at=timezone.now(), answered_by=request.user)


def _upload(request, case):
    """Add a file FOR the client (for example the records we received)."""
    upload = request.FILES.get("file")
    category = case.application_type.document_categories.filter(
        is_firm_provided=True, id=request.POST.get("category") or 0).first()
    if not upload or not category:
        messages.error(request, "Choose a file and what it is.")
        return
    from cases.files import sniff
    if upload.size > 50 * 1024 * 1024 or not (sniff(upload) or upload.name.lower().endswith(".zip")):
        messages.error(request, "Upload a PDF, JPG, PNG or ZIP file under 50 MB.")
        return
    document = Document.objects.create(
        case=case, category=category, file=upload, original_filename=upload.name[:255],
        content_type=(sniff(upload) or ("", ""))[1], size_bytes=upload.size,
        status=Document.Status.APPROVED, reviewed_by=request.user, reviewed_at=timezone.now(),
    )
    send_records_ready(document)
    messages.success(request, "File added. The client has been emailed that it is ready.")
