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
from cases import services
from cases.models import Case, CaseStep, Document, Lead
from cases.monday import REASON_PACKAGE_QUESTION, push_lead
from cases.notifications import send_packet_ready
from catalog.models import DocumentCategory, OfficialForm, Question, WorkflowStepTemplate

SECTIONS = {
    
}
## view functions: resources, help_center
## near any the other portal views

def _client_case(request):
    return (
        Case.objects
        .select_related("package__tier", "application_type", "current_step")
        .filter(client=request.user)
        .order_by("-created_at")
        .first()
    )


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

    if request.method == "POST" and request.POST.get("action") == "complete":
        _complete_step(case, step)
        nxt = _next_open_step()
        return redirect("portal:step", step_id=nxt.id) if nxt else redirect("portal:dashboard")
    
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
        ),
        "can_uncomplete": step.status == CaseStep.Status.COMPLETE and not step.template.is_document_gate,
        "next_step": _next_open_step(),
        "packet_ready": services.packet_ready(case),
        "acuity_owner_id": settings.ACUITY_OWNER_ID,
    })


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

# Quiz question keyword -> the M-477 category orders that answer implies.
INFERENCE_RULES = [
    ("married to", {"yes"}, [3, 4, 5, 6]),
    ("trip outside", {"yes", "unsure"}, [8]),
    ("arrested", {"yes"}, [10, 11, 12, 13]),
    ("income tax", {"no", "unsure"}, [14]),
    ("basic english", {"no", "unsure"}, [15]),
]


def _infer_applicable(case):
    """Pre-toggle conditional categories from the client's quiz answers.
    Runs only on a case's very first visit to the checklist."""
    lead = (
        Lead.objects.filter(converted_user=case.client, likely_eligible=True)
        .order_by("-created_at").first()
    )
    if not lead or not lead.answers:
        return []
    questions = {str(q.id): q.text.lower() for q in
                Question.objects.filter(questionnaire=lead.questionnaire)}
    orders = set()
    for qid, value in lead.answers.items():
        text = questions.get(str(qid), "")
        for keyword, values, category_orders in INFERENCE_RULES:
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

    all_categories = list(
        DocumentCategory.objects.filter(application_type=case.application_type, is_form=False)
        .order_by("order")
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
                    original_filename=upload.name,
                    content_type=upload.content_type or "",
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
        "case": case,
        "active": "documents",
        "required": required,
        "optional": optional,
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
    return ""


def _checklist_ready(case, all_categories, toggled_ids):
    every = list(DocumentCategory.objects.filter(application_type=case.application_type))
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
 
        if action == "upload" and can_edit:
            category = next((c for c in forms if str(c.id) == request.POST.get("category_id")), None)
            upload = request.FILES.get("file")
            error = _validate_upload(category, upload, toggled_ids)
            if error:
                messages.error(request, error)
            else:
                Document.objects.create(
                    case=case, category=category, file=upload,
                    original_filename=upload.name,
                    content_type=upload.content_type or "", size_bytes=upload.size,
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
                messages.success(request, "Application step complete — next up, your documents.")
                return redirect("portal:dashboard")
            messages.error(request, "Upload your completed application draft first.")
            return redirect("portal:application")
 
        return redirect("portal:application")
 
    docs_by_category = {}
    for doc in case.documents.filter(category__is_form=True).select_related("category").order_by("uploaded_at"):
        docs_by_category.setdefault(doc.category_id, []).append(doc)
 
    required, optional = [], []
    for c in forms:
        entry = {"category": c, "docs": docs_by_category.get(c.id, []),
                 "applies": c.is_required or c.id in toggled_ids}
        (required if c.is_required else optional).append(entry)
 
    body_source = (step_template.body if step_template else "").replace(
        "{{ meetings_note }}", case.package.tier.meetings_note or ""
    )
    rendered_body = Template(body_source).render(Context({"case": case}))
 
    return render(request, "portal/application.html", {
        "case": case, "active": "application",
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
        "forms_count": sum(1 for g in groups if g["category"].is_form),
        "docs_count": sum(1 for g in groups if not g["category"].is_form),
        "represented": case.package.tier.includes_representation,
        "fee_waiver": fee_waiver,
    })
 
 
@login_required
def packet_zip(request):
    case = _client_case(request)
    if not case or not services.packet_ready(case):
        return redirect("portal:dashboard")
 
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        docs = case.documents.select_related("category").exclude(status=Document.Status.REJECTED)
        for d in docs:
            folder = ("Application" if d.category.is_form else "Documents")
            safe_cat = "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in d.category.name)[:60]
            with d.file.open("rb") as fh:
                zf.writestr(f"{folder}/{safe_cat}/{d.original_filename}", fh.read())
        fee_waiver = case.applicable_categories.filter(form_code="I-912").exists()
        represented = case.package.tier.includes_representation
        if represented:
            how = ("Your attorney will file your application for you. You don't need "
                   "to send anything to the government yourself. Keep this copy for "
                   "your records.\n")
        elif fee_waiver:
            how = ("Because you are asking for a fee waiver, you must file BY MAIL "
                   "(not online). Here's how:\n\n"
                   "  1. Print your completed Form N-400 from the Application folder and sign it.\n"
                   "  2. Print and sign your Form I-912, and include the proof of income or "
                   "benefits it asks for.\n"
                   "  3. Print a copy of every document in the Documents folder.\n"
                   "  4. Mail everything together to the USCIS address for your state. "
                   "Find the current address at www.uscis.gov/n-400 (it changes, so check).\n"
                   "  5. Keep a copy of everything you mail.\n")
        else:
            how = ("The easiest way to file is ONLINE. Here's how:\n\n"
                   "  1. Go to my.uscis.gov and sign in (or create a free account).\n"
                   "  2. Start Form N-400 and answer the questions. Use the draft in the "
                   "Application folder as your guide — the answers should match.\n"
                   "  3. When USCIS asks for evidence, upload the files from the Documents "
                   "folder. Each folder name tells you what it is.\n"
                   "  4. Pay the filing fee to USCIS and submit.\n"
                   "  5. Write down your receipt number — you'll use it to track your case.\n\n"
                   "Prefer paper? Print and sign your N-400, include copies of every document, "
                   "and mail it to the USCIS address for your state (see www.uscis.gov/n-400).\n")
        zf.writestr("HOW-TO-FILE.txt",
                    "YOUR LEXIMMIGRATE FILING PACKET\n"
                    "================================\n\n"
                    "What's in this folder:\n"
                    "  Application  - your completed application form (and any extra forms)\n"
                    "  Documents    - the documents that support your application, "
                    "sorted by what they prove\n\n"
                    "HOW TO FILE\n-----------\n" + how +
                    "\nQuestions? Log in to your LexImmigrate portal and use Get Help.\n")
    buf.seek(0)
    resp = HttpResponse(buf.read(), content_type="application/zip")
    resp["Content-Disposition"] = f'attachment; filename="LexImmigrate_Filing_Packet_Case{case.pk}.zip"'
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
 
    return render(request, "portal/appointments.html", {
        "case": case,
        "active": "appointments",
        "can_book": can_book,
        "acuity_owner_id": settings.ACUITY_OWNER_ID,
    })

@login_required
def resources(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
 
    has_access = case.package.tier.includes_interview_coaching
 
    return render(request, "portal/resources.html", {
        "case": case,
        "active": "resources",
        "has_access": has_access,
    })

@login_required
def help_center(request):
    case = _client_case(request)
    if not case:
        return redirect("accounts:home")
 
    if request.method == "POST":
        message = request.POST.get("message", "").strip()
        if message:
            lead = Lead.objects.filter(converted_user=request.user).order_by("-created_at").first()
            details = f"Portal help request (Case #{case.pk}, {case.package.tier.name}): {message[:1500]}"
            if lead:
                push_lead(lead, REASON_PACKAGE_QUESTION, details=details)
            from cases.notifications import send_help_request_received
            send_help_request_received(request.user, message)
            messages.success(request, "Your message has been sent — someone will get back to you within 1–3 business days.")
        return redirect("portal:help")
 
    return render(request, "portal/help.html", {
        "case": case,
        "active": "help",
    })