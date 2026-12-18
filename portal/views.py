"""
portal: the authenticated client experience, in an app-shell layout
(sidebar + topbar) modeled on the Hello Divorce reference.

Access rule: portal requires an active Case; a Case only exists because a
payment confirmed — so "has a case" IS the privilege check.
"""

import io, zipfile
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.template import Context, Template
from django.contrib import messages
from django.conf import settings
from django.urls import reverse
from cases import acuity, services
from cases.models import Case, CaseStep, Document, Lead
from cases.notifications import send_packet_ready
from catalog.models import DocumentCategory, OfficialForm, Question, WorkflowStepTemplate
from . import packet_guide

SECTIONS = {

}
## view functions: resources, help_center
## near any the other portal views

def _client_case(request):
    """The case this client is looking at (see cases/selection.py)."""
    from cases.selection import current_case
    return current_case(request)


@login_required
def switch_case(request, case_id):
    """Show a different one of the client's own cases."""
    from cases.selection import client_cases, set_current_case
    case = get_object_or_404(client_cases(request.user), id=case_id)
    set_current_case(request, case)
    if request.GET.get("next") == "upgrade":
        from django.urls import reverse
        from portal.context_processors import BACK_PLACES
        back = request.GET.get("from", "")
        return redirect(reverse("portal:upgrade") + (f"?from={back}" if back in BACK_PLACES else ""))
    return redirect("portal:dashboard")


@login_required
def dashboard(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    steps = list(case.steps.select_related("template").order_by("template__order"))
    done = sum(1 for s in steps if s.status == CaseStep.Status.COMPLETE)
    current_case_step = next(
        (s for s in steps if s.status in (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS)),
        None,
    )

    return render(request, "portal/dashboard.html", {
        "unread_messages": list(case.messages.filter(read_at__isnull=True)[:2]),
        "show_welcome": case.welcomed_at is None,
        "next_appointment": _next_meeting(case),
        "upgrade_offer": _upgrade_offer(case),
        "all_done": bool(steps) and all(st.status == CaseStep.Status.COMPLETE for st in steps),
        "review_tier": case.package.tier.includes_document_review,
        "represented": case.package.tier.includes_representation,
        "case": case,
        "steps": steps,
        "current_case_step": current_case_step,
        "done_count": done,
        "total_count": len(steps),
        "pct": int(done / len(steps) * 100) if steps else 0,
        "active": "case",
        "packet_ready": services.packet_ready(case),
    })


@login_required
def section(request, key):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    if key not in SECTIONS:
        raise Http404
    return render(request, "portal/section.html", {
        "case": case,
        "section": SECTIONS[key],
        "active": key,
    })


@login_required
def step_detail(request, step_id):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    step = get_object_or_404(
        CaseStep.objects.select_related("template"), id=step_id, case=case,
    )
    if step.status == CaseStep.Status.LOCKED:
        return redirect("portal:dashboard")
    if step.template.is_document_gate:
        return redirect("portal:documents")
    if step.template.is_application_step:
        return redirect("portal:application")

    def _next_open_step():
        nxt = (case.steps.select_related("template")
               .filter(template__order__gt=step.template.order)
               .order_by("template__order").first())
        return nxt if nxt and nxt.status != CaseStep.Status.LOCKED else None

    firm_step = services.is_firm_step(case, step) and case.application_type.firm_files

    if request.method == "POST" and request.POST.get("action") == "complete" and not firm_step:
        _complete_step(case, step)
        nxt = _next_open_step()
        if nxt:
            return redirect("portal:step", step_id=nxt.id)
        # That was the last step: finish with the closing page.
        if not case.steps.exclude(status=CaseStep.Status.COMPLETE).exists():
            return redirect("portal:finish")
        return redirect("portal:dashboard")

    if request.method == "POST" and request.POST.get("action") == "uncomplete":
        _uncomplete_step(case, step)
        return redirect("portal:step", step_id=step.id)

    body_source = step.template.body.replace(
        "{{ meetings_note }}", case.package.tier.meetings_note or ""
    )
    rendered_body = Template(body_source).render(Context({"case": case}))

    return render(request, "portal/step_detail.html", {
        "case": case,
        "step": step,
        "active": "case",
        "rendered_body": rendered_body,
        "can_self_complete": (
            step.status in (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS)
            and not step.template.is_document_gate
            and not firm_step
        ),
        "can_uncomplete": (step.status == CaseStep.Status.COMPLETE
                           and not step.template.is_document_gate and not firm_step),
        "firm_step": firm_step,
        "packet_ready": services.packet_ready(case),
        "mt": (acuity.meeting_summary(case)
               if step.template.requires_attorney_meeting else None),
        "is_study_step": step.template.is_study_step,
        "has_study_program": (case.application_type.has_study_resources
                              and case.package.tier.includes_interview_coaching),
        "acuity_owner_id": settings.ACUITY_OWNER_ID,
        "acuity_prefill": _acuity_prefill(request.user),
        **_step_nav(case, step),
    })


def _step_nav(case, case_step):
    """Where a step sits in THIS client's journey: its number (1, 2, 3... with
    no gaps, even when the package skips a step), the total, the step before,
    and the step after if it is open. Used by every step page."""
    steps = list(case.steps.select_related("template").order_by("template__order"))
    for number, s in enumerate(steps, start=1):
        s.number = number
    if case_step is None or case_step.id not in [s.id for s in steps]:
        return {"step_number": None, "step_total": len(steps), "prev_step": None, "next_step": None}
    index = [s.id for s in steps].index(case_step.id)
    following = steps[index + 1] if index + 1 < len(steps) else None
    return {
        "step_number": index + 1,
        "step_total": len(steps),
        "prev_step": steps[index - 1] if index > 0 else None,
        "next_step": following if following and following.status != CaseStep.Status.LOCKED else None,
    }


def _complete_step(case, step):
    if step.template.is_document_gate:
        return
    if step.status not in (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS):
        return

    step.status = CaseStep.Status.COMPLETE
    step.completed_at = timezone.now()
    step.save(update_fields=["status", "completed_at"])

    next_step = (
        case.steps
        .select_related("template")
        .filter(template__order__gt=step.template.order)
        .order_by("template__order")
        .first()
    )
    if next_step:
        blocked = (
            next_step.template.requires_review_to_unlock
            and case.package.tier.includes_document_review
            and case.status != Case.Status.ACTIVE
        )
        if next_step.status == CaseStep.Status.LOCKED and not blocked:
            next_step.status = CaseStep.Status.AVAILABLE
            next_step.save(update_fields=["status"])
        case.current_step = next_step.template
        case.save(update_fields=["current_step"])

def _uncomplete_step(case, step):
    if step.status != CaseStep.Status.COMPLETE:
        return
    step.status = CaseStep.Status.AVAILABLE
    step.completed_at = None
    step.save(update_fields=["status", "completed_at"])

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
MAX_UPLOAD_BYTES = 15 * 1024 * 1024   # 15 MB

# Per application: (keyword in the quiz question, answers that count,
# the document category orders that answer implies).
INFERENCE_RULES = {
    # N-400: category orders follow the USCIS M-477 checklist.
    "N-400": [
        ("married to", {"yes"}, [3, 4, 5, 6]),
        ("trip outside", {"yes", "unsure"}, [8]),
        ("arrested", {"yes"}, [10, 11, 12, 13]),
        ("income tax", {"no", "unsure"}, [14]),
        ("basic english", {"no", "unsure"}, [15]),
    ],
    # I-90: the reason for the new card decides the extra documents.
    "FOIA": [
        ("court hearing", {"yes"}, [2]),
        ("whose immigration records", {"other"}, [3]),
    ],
    "DACA": [
        ("arrested", {"yes"}, [4]),
        ("left the united states", {"parole", "no_parole"}, [5]),
    ],
    "I-765": [
        ("which of these describes you", {"renew"}, [4]),
    ],
    "I-90": [
        ("why do you need a new card", {"name_change"}, [2]),
        ("why do you need a new card", {"mistake"}, [3]),
        ("why do you need a new card", {"never_received"}, [4]),
    ],
}


def _infer_applicable(case):
    """Pre-toggle conditional categories from the client's quiz answers.
    Runs only on a case's very first visit to the checklist."""
    rules = INFERENCE_RULES.get(case.application_type.code, [])
    lead = (
        Lead.objects.filter(
            converted_user=case.client, likely_eligible=True,
            questionnaire__application_type=case.application_type,
        )
        .order_by("-created_at").first()
    )
    if not lead or not lead.answers or not rules:
        return []
    questions = {str(q.id): q.text.lower() for q in
                Question.objects.filter(questionnaire=lead.questionnaire)}
    orders = set()
    for qid, value in lead.answers.items():
        text = questions.get(str(qid), "")
        for keyword, values, category_orders in rules:
            if keyword in text and str(value).lower() in values:
                orders.update(category_orders)
    return list(
        DocumentCategory.objects.filter(
            application_type=case.application_type, order__in=orders
        )
    )


@login_required
def documents(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    can_edit = services.client_can_edit_documents(case)
    frozen = case.status == Case.Status.PENDING_REVIEW

    chosen_option_ids = set(case.options.values_list("id", flat=True))
    all_categories = [
        c for c in DocumentCategory.objects.filter(
            application_type=case.application_type, is_form=False, is_firm_provided=False,
        ).order_by("order")
        if c.only_for_option_id is None or c.only_for_option_id in chosen_option_ids
    ]
    # Files our team uploaded for the client (e.g. the records we obtained).
    from_firm = list(
        case.documents.filter(category__is_firm_provided=True)
        .select_related("category").order_by("-uploaded_at")
    )

    # First visit: pre-toggle from quiz answers.
    if (can_edit and not case.applicable_categories.exists()
            and not case.documents.exists() and case.documents_submitted_at is None):
        inferred = _infer_applicable(case)
        if inferred:
            case.applicable_categories.set(inferred)

    toggled_ids = set(case.applicable_categories.values_list("id", flat=True))

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "toggles" and can_edit:
            ids = request.POST.getlist("applies")
            case.applicable_categories.set(
                DocumentCategory.objects.filter(
                    application_type=case.application_type, id__in=ids,
                    is_required=False,
                )
            )
            messages.success(request, "Your checklist has been updated.")
            return redirect("portal:documents")

        if action == "upload" and can_edit:
            category = next((c for c in all_categories
                            if str(c.id) == request.POST.get("category_id")), None)
            upload = request.FILES.get("file")
            error = _validate_upload(category, upload, toggled_ids)
            if error:
                messages.error(request, error)
            else:
                Document.objects.create(
                    case=case, category=category, file=upload,
                    original_filename=upload.name[:255],
                    content_type=_real_type(upload),
                    size_bytes=upload.size,
                )
                messages.success(request, f"Uploaded to “{category.name}”.")
            cat_id = request.POST.get("category_id", "")
            return redirect(f"{reverse('portal:documents')}#cat-{cat_id}")

        if action == "delete" and can_edit:
            case.documents.filter(
                id=request.POST.get("document_id"),
                status__in=[Document.Status.UPLOADED, Document.Status.NEEDS_REVISION],
            ).delete()
            return redirect("portal:documents")

        if action == "submit":
            if _checklist_ready(case, all_categories, toggled_ids):
                if case.package.tier.includes_document_review:
                    services.submit_for_review(case)
                    messages.success(request, "Submitted — your attorney will review your documents. You can keep working on your next steps in the meantime.")
                else:
                    services.self_certify(case)
                    messages.success(request, "Checklist complete — your next step is unlocked.")
            else:
                messages.error(request, "Every section that applies to you needs at least one document first.")
            return redirect("portal:documents")

        if action == "withdraw" and frozen:
            services.withdraw_review(case)
            messages.success(request, "Submission withdrawn — you can edit your documents again.")
            return redirect("portal:documents")

        if action == "reopen":
            services.reopen_self_certified(case)
            messages.success(request, "Checklist reopened — make your changes, then confirm again when you're done.")
            return redirect("portal:documents")

        return redirect("portal:documents")

    # ---- build display structure -------------------------------------------
    docs_by_category = {}
    for doc in case.documents.select_related("category").order_by("uploaded_at"):
        docs_by_category.setdefault(doc.category_id, []).append(doc)

    required, optional = [], []
    for c in all_categories:
        entry = {
            "category": c,
            "docs": docs_by_category.get(c.id, []),
            "applies": c.is_required or c.id in toggled_ids,
        }
        (required if c.is_required else optional).append(entry)

    applicable = [e for e in required + optional if e["applies"]]
    with_docs = sum(1 for e in applicable if e["docs"])
    needs_fixes = case.documents.filter(status=Document.Status.NEEDS_REVISION).exists()

    return render(request, "portal/documents.html", {
        **_step_nav(case, case.steps.filter(template__is_document_gate=True).first()),
        "case": case,
        "active": "case",
        "required": required,
        "optional": optional,
        "has_applicable_optional": any(e["applies"] for e in optional),
        "from_firm": from_firm,
        "firm_files": case.application_type.firm_files,
        "can_edit": can_edit,
        "frozen": frozen,
        "review_tier": case.package.tier.includes_document_review,
        "applicable_count": len(applicable),
        "with_docs_count": with_docs,
        "ready": with_docs == len(applicable) and len(applicable) > 0,
        "needs_fixes": needs_fixes,
        "packet_ready": services.packet_ready(case),
        "can_reopen": (case.status == Case.Status.ACTIVE
                       and not case.package.tier.includes_document_review),
    })


def _validate_upload(category, upload, toggled_ids):
    if category is None:
        return "Choose a document section to upload into."
    if not (category.is_required or category.id in toggled_ids):
        return "That section isn't marked as applying to you."
    if upload is None:
        return "Choose a file to upload."
    name = upload.name.lower()
    if not any(name.endswith(ext) for ext in ALLOWED_EXTENSIONS):
        return "Please upload a PDF, JPG, or PNG file."
    if upload.size > MAX_UPLOAD_BYTES:
        return "That file is larger than 15 MB — please compress or rescan it."
    # Check what the file really is, not just its name: a renamed web page or
    # program must never be stored as a "PDF".
    from cases.files import sniff
    if sniff(upload) is None:
        return "That file doesn't look like a real PDF, JPG, or PNG. Please export or scan it again."
    return ""


def _real_type(upload):
    from cases.files import sniff
    found = sniff(upload)
    return found[1] if found else ""


def _checklist_ready(case, all_categories, toggled_ids):
    chosen_option_ids = set(case.options.values_list("id", flat=True))
    every = [
        c for c in DocumentCategory.objects.filter(
            application_type=case.application_type, is_firm_provided=False)
        if c.only_for_option_id is None or c.only_for_option_id in chosen_option_ids
    ]
    doc_cat_ids = set(case.documents.values_list("category_id", flat=True))
    waive_forms = case.package.tier.includes_representation
    any_applicable = False
    for c in every:
        if c.is_form and waive_forms:
            continue
        applicable = c.is_required or c.id in toggled_ids
        if not applicable:
            continue
        any_applicable = True
        if c.id not in doc_cat_ids:
            return False
    return any_applicable

@login_required
def application(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    step_template = WorkflowStepTemplate.objects.filter(
        application_type=case.application_type, is_application_step=True
    ).first()
    case_step = case.steps.filter(template=step_template).first() if step_template else None
    if case_step and case_step.status == CaseStep.Status.LOCKED:
        return redirect("portal:dashboard")

    can_edit = case.status == Case.Status.GATHERING
    forms = list(
        DocumentCategory.objects.filter(application_type=case.application_type, is_form=True)
        .order_by("order")
    )
    toggled_ids = set(case.applicable_categories.values_list("id", flat=True))

    if request.method == "POST":
        action = request.POST.get("action")

        if action == "toggles" and can_edit:
            chosen = set(int(x) for x in request.POST.getlist("applies") if x.isdigit())
            keep = set(case.applicable_categories.exclude(is_form=True).values_list("id", flat=True))
            form_ids = {f.id for f in forms if not f.is_required}
            case.applicable_categories.set(
                DocumentCategory.objects.filter(id__in=keep | (chosen & form_ids))
            )
            messages.success(request, "Updated which forms apply to you.")
            return redirect("portal:application")

        if action == "toggle_one" and can_edit:
            # "I need this form" / "I don't need this form" on one extra form.
            category = next((c for c in forms if str(c.id) == request.POST.get("category_id")
                             and not c.is_required), None)
            if category:
                if category.id in toggled_ids:
                    case.applicable_categories.remove(category)
                else:
                    case.applicable_categories.add(category)
            return redirect(f"{reverse('portal:application')}#cat-{request.POST.get('category_id', '')}")

        if action == "upload" and can_edit:
            category = next((c for c in forms if str(c.id) == request.POST.get("category_id")), None)
            upload = request.FILES.get("file")
            error = _validate_upload(category, upload, toggled_ids)
            if error:
                messages.error(request, error)
            else:
                Document.objects.create(
                    case=case, category=category, file=upload,
                    original_filename=upload.name[:255],
                    content_type=_real_type(upload), size_bytes=upload.size,
                )
                messages.success(request, f"Uploaded to “{category.name}”.")
            return redirect(f"{reverse('portal:application')}#cat-{request.POST.get('category_id', '')}")

        if action == "delete" and can_edit:
            case.documents.filter(
                id=request.POST.get("document_id"),
                status__in=[Document.Status.UPLOADED, Document.Status.NEEDS_REVISION],
            ).delete()
            return redirect("portal:application")

        if action == "complete" and case_step and case_step.status in (
            CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS
        ):
            if _forms_ready(case, forms, toggled_ids):
                _complete_step(case, case_step)
                messages.success(request, "Step complete. Next up: your documents.")
                # Go straight to the next step rather than back to Your Case.
                following = _step_nav(case, case_step)["next_step"]
                if following:
                    return redirect("portal:step", following.id)
                return redirect("portal:dashboard")
            messages.error(request, "Upload your completed application draft first.")
            return redirect("portal:application")

        return redirect("portal:application")

    docs_by_category = {}
    for doc in case.documents.filter(category__is_form=True).select_related("category").order_by("uploaded_at"):
        docs_by_category.setdefault(doc.category_id, []).append(doc)

    # The blank form to download for each form category (matched by form code).
    official = {
        f.code: f for f in OfficialForm.objects.filter(
            application_type=case.application_type, is_active=True)
    }
    required, optional = [], []
    for c in forms:
        entry = {"category": c, "docs": docs_by_category.get(c.id, []),
                 "applies": c.is_required or c.id in toggled_ids,
                 "official": official.get(c.form_code)}
        (required if c.is_required else optional).append(entry)

    body_source = (step_template.body if step_template else "").replace(
        "{{ meetings_note }}", case.package.tier.meetings_note or ""
    )
    rendered_body = Template(body_source).render(Context({"case": case}))

    return render(request, "portal/application.html", {
        **_step_nav(case, case_step),
        "case": case, "active": "case",
        "step_template": step_template, "case_step": case_step,
        "rendered_body": rendered_body,
        "required": required, "optional": optional,
        "can_edit": can_edit,
        "represented": case.package.tier.includes_representation,
        "ready": _forms_ready(case, forms, toggled_ids),
        "is_complete": bool(case_step and case_step.status == CaseStep.Status.COMPLETE),
    })

@login_required
def packet(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    if not services.packet_ready(case):
        return redirect("portal:dashboard")

    docs = (case.documents.select_related("category")
            .exclude(status=Document.Status.REJECTED)
            .order_by("category__is_form", "category__order", "uploaded_at"))
    # is_form=True sorts after False, so reverse to put forms first:
    docs = sorted(docs, key=lambda d: (not d.category.is_form, d.category.order, d.uploaded_at))

    groups = []
    for d in docs:
        if not groups or groups[-1]["category"].id != d.category_id:
            groups.append({"category": d.category, "docs": []})
        groups[-1]["docs"].append(d)

    applicable_ids = set(case.applicable_categories.values_list("id", flat=True))
    fee_waiver = any(c.form_code == "I-912" for c in case.applicable_categories.all())

    return render(request, "portal/packet.html", {
        "case": case, "active": "packet",
        "groups": groups,
        "guide_filename": packet_guide.GUIDE_FILENAME,
        "file_step": case.steps.filter(template__requires_review_to_unlock=True)
                     .exclude(status=CaseStep.Status.LOCKED).first(),
        "form_code": case.application_type.main_form_code or "application",
        "forms_count": sum(1 for g in groups if g["category"].is_form),
        "docs_count": sum(1 for g in groups if not g["category"].is_form),
        "represented": case.package.tier.includes_representation,
        "fee_waiver": fee_waiver,
    })


@login_required
def packet_zip(request):
    """The whole filing packet as one ZIP: the how-to-file guide (PDF) on top,
    then the Application and Documents folders."""
    case = _client_case(request)
    if not case or not services.packet_ready(case):
        return redirect("portal:dashboard")

    entries = packet_guide.packet_entries(case)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(packet_guide.GUIDE_FILENAME, packet_guide.build_guide_pdf(case, entries))
        for entry in entries:
            with entry["document"].file.open("rb") as fh:
                zf.writestr(entry["path"], fh.read())
    buf.seek(0)
    resp = HttpResponse(buf.read(), content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="LexImmigrate_Filing_Packet_Case{case.pk}.zip"'
    return resp


@login_required
def packet_guide_pdf(request):
    """Just the how-to-file guide, for clients who want to read or print it
    without downloading the whole packet."""
    case = _client_case(request)
    if not case or not services.packet_ready(case):
        return redirect("portal:dashboard")

    resp = HttpResponse(packet_guide.build_guide_pdf(case), content_type="application/pdf")
    resp["Content-Disposition"] = 'inline; filename="LexImmigrate - How to file.pdf"'
    return resp


def _forms_ready(case, forms, toggled_ids):
    if case.package.tier.includes_representation:
        return True
    doc_cat_ids = set(case.documents.values_list("category_id", flat=True))
    for c in forms:
        if (c.is_required or c.id in toggled_ids) and c.id not in doc_cat_ids:
            return False
    return True

@login_required
def my_forms(request):
    """Read-only list of the forms this client has uploaded."""
    return _my_files(request, forms=True)


@login_required
def my_documents(request):
    """Read-only list of the documents this client has uploaded, plus any
    files our team has added for them."""
    return _my_files(request, forms=False)


def _my_files(request, forms):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    uploaded = (
        case.documents.filter(category__is_form=forms, category__is_firm_provided=False)
        .exclude(status=Document.Status.REJECTED)
        .select_related("category").order_by("category__order", "uploaded_at")
    )
    groups = []
    for doc in uploaded:
        if not groups or groups[-1]["category"].id != doc.category_id:
            groups.append({"category": doc.category, "docs": []})
        groups[-1]["docs"].append(doc)

    from_firm = [] if forms else list(
        case.documents.filter(category__is_firm_provided=True)
        .select_related("category").order_by("-uploaded_at")
    )

    # Where the client goes to add or change files: the matching journey step,
    # if it is open to them yet.
    if forms:
        step = case.steps.filter(template__is_application_step=True).first()
        edit_url = reverse("portal:application")
    else:
        step = case.steps.filter(template__is_document_gate=True).first()
        edit_url = reverse("portal:documents")
    step_open = bool(step and step.status != CaseStep.Status.LOCKED)

    return render(request, "portal/my_files.html", {
        "case": case,
        "active": "my_forms" if forms else "my_documents",
        "showing_forms": forms,
        "groups": groups,
        "from_firm": from_firm,
        "file_count": sum(len(g["docs"]) for g in groups),
        "edit_url": edit_url if step_open else "",
        "step_title": step.template.title if step else "",
    })


@login_required
def forms_library(request):
    """Every official form for this application, explained in plain English,
    each linking to its official USCIS page. Open at any point in the journey."""
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    all_forms = OfficialForm.objects.filter(
        application_type=case.application_type, is_active=True
    ).order_by("order")

    # One section per group, in the order the groups are declared on the model.
    groups = []
    for value, label in OfficialForm.Group.choices:
        members = [f for f in all_forms if f.group == value]
        if members:
            groups.append({"key": value, "label": label, "forms": members})

    return render(request, "portal/forms.html", {
        "case": case,
        "active": "forms",
        "groups": groups,
        "represented": case.package.tier.includes_representation,
    })


@login_required
def appointments(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    tier = case.package.tier
    can_book = tier.included_meetings > 0 or tier.includes_representation
    mt = acuity.meeting_summary(case) if can_book else None
    # Once every included meeting is booked, the scheduler is hidden.
    used_up = bool(mt and mt["included"] and mt["remaining"] == 0)

    return render(request, "portal/appointments.html", {
        "case": case,
        "active": "appointments",
        "can_book": can_book,
        "mt": mt,
        "used_up": used_up,
        "can_upgrade": bool(used_up and services.upgrade_options(case)),
        "acuity_owner_id": settings.ACUITY_OWNER_ID,
        "acuity_prefill": _acuity_prefill(request.user),
    })

@login_required
def resources(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    # Only applications with a test to study for have this page.
    if not case.application_type.has_study_resources:
        return redirect("portal:dashboard")

    # Everyone can study at any time, whatever step they are on. What the
    # package adds is interview preparation with an attorney.
    return render(request, "portal/resources.html", {
        "case": case,
        "active": "resources",
        "has_coaching": case.package.tier.includes_interview_coaching,
        "study_step": (case.steps.select_related("template")
                       .filter(template__is_study_step=True).exclude(status="locked").first()),
        "can_upgrade": bool(services.upgrade_options(case)),
    })

@login_required
def messages_inbox(request):
    """Updates about the case and messages from the firm, newest first.
    Opening the page marks everything as read."""
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")

    inbox = list(case.messages.prefetch_related("replies_to"))
    unread_ids = [m.id for m in inbox if m.read_at is None]
    if unread_ids:
        case.messages.filter(id__in=unread_ids).update(read_at=timezone.now())
    for m in inbox:
        m.is_new = m.id in unread_ids          # still highlighted on this visit

    return render(request, "portal/messages.html", {
        "case": case,
        "active": "messages",
        "inbox": inbox,
        "nav_unread_messages": 0,              # they are looking at them now
    })


@login_required
def welcome_done(request):
    """The client closed the welcome introduction: don't show it again."""
    case = _client_case(request)
    if case and request.method == "POST" and case.welcomed_at is None:
        case.welcomed_at = timezone.now()
        case.save(update_fields=["welcomed_at"])
    return redirect("portal:dashboard")


@login_required
def help_center(request):
    """Help: the assistant (when it's on for clients), common questions, and
    ways to reach a person."""
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    return render(request, "portal/help.html", {
        "case": case,
        "active": "help",
        "assistant_on": getattr(settings, "ASSISTANT_MODE", "off") == "clients",
        "past_questions": _past_questions(request.user, case),
    })


def _past_questions(user, case):
    from assistant.models import Exchange
    return Exchange.objects.filter(user=user, case=case, by_staff=False).count()


def _help_topics():
    from cases.models import HelpRequest
    return HelpRequest.Topic.choices
HELP_WEEKLY_LIMIT = 3      # questions per 7 days before we suggest attorney time


@login_required
def help_message(request):
    """Write to the team. The firm gets an email and sees the question on the
    staff case page; the answer comes back as a Message. One way on purpose:
    the portal is not a chat, and case advice belongs in attorney meetings."""
    from cases.models import HelpRequest
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    from datetime import timedelta
    week_ago = timezone.now() - timedelta(days=7)
    recent = HelpRequest.objects.filter(case__client=request.user, created_at__gte=week_ago).count()
    at_limit = recent >= HELP_WEEKLY_LIMIT
    error = ""
    message = request.GET.get("q", "")[:800]
    topic = "other"

    if request.method == "POST":
        message = request.POST.get("message", "").strip()[:4000]
        topic = request.POST.get("topic") if request.POST.get("topic") in dict(_help_topics()) else "other"
        if at_limit:
            error = "limit"
        elif not message:
            error = "empty"
        else:
            HelpRequest.objects.create(case=case, topic=topic, message=message)
            from cases.notifications import notify_firm_help_request, send_help_request_received
            send_help_request_received(request.user, message)
            notify_firm_help_request(case, request.user, message)
            messages.success(request, "Your message is sent. Someone from our team will reply "
                                      "within 1 to 3 business days, by email and in Messages.")
            from django.urls import reverse
            return redirect(reverse("portal:help_message") + _from_query(request))

    return render(request, "portal/help_message.html", {
        "case": case,
        "active": "help",
        "topics": _help_topics(),
        "topic": topic,
        "message": message,
        "error": error,
        "at_limit": at_limit,
    })


# --- Upgrade to a higher package ------------------------------------------------

@login_required
def meetings_block(request):
    """Fresh meeting count for the Appointments page and the meeting step.
    Called by the page right after the client books, cancels or reschedules
    inside the scheduler, so the count updates without a reload."""
    from django.core.cache import cache
    from django.http import JsonResponse
    from django.template.loader import render_to_string
    case = _client_case(request)
    if not case:
        return JsonResponse({}, status=404)
    cache.delete(f"acuity:all:{request.user.email.lower()}")
    mt = acuity.meeting_summary(case)
    return JsonResponse({
        "html": render_to_string("portal/_meetings.html", {"mt": mt}, request=request),
        "used": mt["used"],
        "used_up": bool(mt["included"] and mt["remaining"] == 0),
    })


def _next_meeting(case):
    """The client's next booked meeting for this service, for the dashboard."""
    tier = case.package.tier
    if not (tier.included_meetings or tier.includes_representation):
        return None
    return next(iter(acuity.meeting_summary(case)["upcoming"]), None)


def _acuity_prefill(user):
    """Fills in the client's name and email on the scheduling page, so they do
    not have to type them again. Added to the scheduler's address."""
    from urllib.parse import urlencode
    fields = {"firstName": user.first_name, "lastName": user.last_name, "email": user.email}
    return urlencode({k: v for k, v in fields.items() if v})


@login_required
def finish(request):
    """The closing page, shown when every step is complete. Asks (optionally)
    what the decision was, and celebrates an approval."""
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    if case.steps.exclude(status=CaseStep.Status.COMPLETE).exists():
        return redirect("portal:dashboard")
    if request.method == "POST":
        answer = request.POST.get("outcome", "")
        if answer in Case.Outcome.values:
            case.outcome = answer
            case.outcome_reported_at = timezone.now()
            case.save(update_fields=["outcome", "outcome_reported_at"])
        return redirect("portal:finish")
    return render(request, "portal/finish.html", {
        "case": case, "active": "case",
        "asks_decision": not case.application_type.firm_files,
        "changing": request.GET.get("change") == "1",
    })


def _upgrade_offer(case):
    """The next package up, for the small offer at the bottom of Your Case."""
    options = services.upgrade_options(case)
    if not options:
        return None
    package, difference = options[0]
    return {"package": package, "difference": f"${difference / 100:,.0f}",
            "more": len(options) - 1}


def _from_query(request):
    """Keeps ?from=<key> when sending someone back to the same page."""
    from portal.context_processors import BACK_PLACES
    key = request.GET.get("from", "")
    return f"?from={key}" if key in BACK_PLACES else ""


@login_required
def upgrade(request):
    """Shows the higher packages for this client's service and what each one
    costs to move up to (the difference in price). Choosing one starts a
    Stripe payment for that difference; the case changes only when Stripe
    confirms the payment (see checkout.views._fulfill)."""
    import stripe
    from django.conf import settings
    from django.urls import reverse
    from cases.models import Payment

    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    options = services.upgrade_options(case)
    error = ""

    if request.method == "POST":
        chosen = next(((p, diff) for p, diff in options
                       if str(p.id) == request.POST.get("package")), None)
        if not chosen:
            error = "Please choose a package."
        elif request.POST.get("acknowledge") != "yes":
            error = "Please tick the box to confirm you understand the payment is non-refundable."
        else:
            package, difference = chosen
            payment = Payment.objects.create(
                user=request.user, package=package, amount_cents=difference,
                currency=package.currency, upgrade_for=case,
            )
            stripe.api_key = settings.STRIPE_SECRET_KEY
            session = stripe.checkout.Session.create(
                mode="payment",
                line_items=[{
                    "price_data": {
                        "currency": package.currency.lower(),
                        "unit_amount": difference,
                        "product_data": {"name": (
                            f"LexImmigrate upgrade to {package.tier.name} — "
                            f"{package.application_type.name}")},
                    },
                    "quantity": 1,
                }],
                customer_email=request.user.email,
                client_reference_id=str(payment.id),
                metadata={"payment_id": str(payment.id), "upgrade": "yes"},
                success_url=request.build_absolute_uri(reverse("portal:upgrade_done"))
                            + "?session_id={CHECKOUT_SESSION_ID}",
                cancel_url=request.build_absolute_uri(reverse("portal:upgrade") + _from_query(request)),
            )
            payment.stripe_checkout_session_id = session.id
            payment.save(update_fields=["stripe_checkout_session_id"])
            return redirect(session.url, permanent=False)

    return render(request, "portal/upgrade.html", {
        "case": case,
        "active": "case",
        "error": error,
        "options": [
            {"package": p, "difference": f"${diff / 100:,.0f}"} for p, diff in options
        ],
    })


@login_required
def upgrade_done(request):
    """Where Stripe sends the client back. Reads the payment; never changes it."""
    from cases.models import Payment
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
    payment = (Payment.objects.select_related("package__tier")
               .filter(user=request.user, upgrade_for=case,
                       stripe_checkout_session_id=request.GET.get("session_id", ""))
               .first())
    if not payment:
        return redirect("portal:upgrade")
    return render(request, "portal/upgrade_done.html", {
        "case": case, "active": "case", "payment": payment,
        "paid": payment.status == Payment.Status.PAID,
    })

