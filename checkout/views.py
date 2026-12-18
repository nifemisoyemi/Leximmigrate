import logging
"""
checkout: the conversion flow — package selection, non-refundable confirmation,
account handoff (accounts app), and Stripe payment.

Money truth lives in the webhook: a Payment is only marked PAID (and a Case only
created) when Stripe's signed checkout.session.completed event arrives. The
success page merely reads that state.
"""

import stripe
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from cases.models import Case, CaseStep, Lead, Payment
from cases.monday import REASON_PACKAGE_QUESTION, push_lead
from catalog.models import Package, WorkflowStepTemplate
from quiz.views import LEAD_KEY

stripe.api_key = settings.STRIPE_SECRET_KEY

logger = logging.getLogger(__name__)
CHECKOUT_KEY = "checkout"          # {"package_id": int, "acknowledged": True}
HELP_SENT_KEY = "checkout_help_sent"


# --- helpers -----------------------------------------------------------------

def _eligible_lead(request):
    """The session's Lead — or, for a logged-in user with no session (new
    device, later visit), their most recent eligible converted lead, restored
    into the session so the rest of the flow works unchanged."""
    lead_id = request.session.get(LEAD_KEY)
    lead = None
    if lead_id:
        lead = (
            Lead.objects
            .select_related("recommended_package__tier", "questionnaire__application_type")
            .filter(id=lead_id, likely_eligible=True)
            .first()
        )
    if lead is None and request.user.is_authenticated:
        lead = (
            Lead.objects
            .select_related("recommended_package__tier", "questionnaire__application_type")
            .filter(converted_user=request.user, likely_eligible=True)
            .order_by("-created_at")
            .first()
        )
        if lead:
            request.session[LEAD_KEY] = lead.id
    return lead


def _lead_application_code(lead):
    """The application a lead took the eligibility quiz for. Packages offered
    at checkout must belong to this application."""
    if lead.questionnaire_id:
        return lead.questionnaire.application_type.code
    return "N-400"       # leads from before there was more than one application


def _options_for(package):
    """The choices a client makes when buying this package (e.g. which
    agencies a records request goes to). Empty for most packages."""
    return list(package.application_type.options.filter(is_active=True).order_by("order"))


def _chosen_options(package, option_ids):
    """The valid chosen options for this package, from ids kept in the session."""
    wanted = {int(i) for i in (option_ids or []) if str(i).isdigit()}
    return [o for o in _options_for(package) if o.id in wanted]


# --- package selection -------------------------------------------------------

def packages(request):
    lead = _eligible_lead(request)
    if not lead:
        return redirect("quiz:start")

    package_list = list(
        Package.objects
        .filter(application_type__code=_lead_application_code(lead), is_active=True)
        .select_related("tier", "application_type")
        .order_by("tier__level")
    )
    return render(request, "checkout/packages.html", {
        "lead": lead,
        "application": lead.questionnaire.application_type if lead.questionnaire_id else None,
        "packages": package_list,
        "recommended_id": lead.recommended_package_id,
        "help_sent": request.session.get(HELP_SENT_KEY, False),
    })


def confirm(request, package_id):
    lead = _eligible_lead(request)
    if not lead:
        return redirect("quiz:start")

    package = get_object_or_404(
        Package.objects.select_related("tier"),
        id=package_id, application_type__code=_lead_application_code(lead), is_active=True,
    )

    options = _options_for(package)

    def page(error="", chosen_ids=None):
        if chosen_ids is None:
            chosen_ids = {o.id for o in options if o.is_default}
        return render(request, "checkout/confirm.html", {
            "package": package,
            "options": options,
            "main_option_count": sum(1 for o in options if not o.is_addon),
            "chosen_ids": chosen_ids,
            "total_display": f"${package.total_for(o for o in options if o.id in chosen_ids) / 100:,.0f}",
            "error": error,
        })

    if request.method == "POST":
        chosen = _chosen_options(package, request.POST.getlist("options"))
        chosen_ids = {o.id for o in chosen}
        if options and not chosen:
            return page("Please choose at least one.", chosen_ids)
        if chosen and all(o.is_addon for o in chosen):
            return page("An add-on can't be bought by itself. Please also choose at least one "
                        "of the main options.", chosen_ids)
        if request.POST.get("acknowledge") != "on" or request.POST.get("agree_terms") != "on":
            return page("Please check both boxes to continue — the refund policy and the terms.",
                        chosen_ids if options else None)
        request.session[CHECKOUT_KEY] = {
            "package_id": package.id, "acknowledged": True,
            "option_ids": sorted(chosen_ids),
        }
        if request.user.is_authenticated:
            return redirect("checkout:pay")
        return redirect("accounts:register")

    return page()


def help_me(request):
    if request.method != "POST":
        return redirect("checkout:packages")
    lead = _eligible_lead(request)
    if not lead:
        return redirect("quiz:start")

    from config.security import client_ip, throttle
    if not request.session.get(HELP_SENT_KEY) and throttle("help-ip", client_ip(request), 10, 3600):
        rec = lead.recommended_package.tier.name if lead.recommended_package else "none"
        push_lead(lead, REASON_PACKAGE_QUESTION, details=f"Recommended: {rec}. Wants help choosing a package.")
        request.session[HELP_SENT_KEY] = True
        messages.success(request, "Your information is with our team. Someone will reach out within 1 to 3 business days to help you choose the right package.")
    return redirect("checkout:packages")


# --- payment -----------------------------------------------------------------

@login_required
def pay(request):
    """Order summary + the button that starts Stripe Checkout."""
    state = request.session.get(CHECKOUT_KEY)
    if not state:
        return redirect("checkout:packages")

    package = get_object_or_404(
        Package.objects.select_related("tier", "application_type"),
        id=state["package_id"], is_active=True,
    )

    # A client can buy several services, but only one case per service. If
    # they already have this one, show it (to get more help on it, they
    # upgrade from inside the portal).
    existing = request.user.cases.filter(application_type=package.application_type).first()
    if existing:
        from cases.selection import set_current_case
        set_current_case(request, existing)
        messages.info(request, f"You already have {package.application_type.display_name}. "
                               "Here is your case.")
        return redirect("portal:dashboard")

    # Choices made on the confirm page (e.g. agencies). A package that has
    # choices cannot be paid for without at least one.
    chosen = _chosen_options(package, state.get("option_ids"))
    if _options_for(package) and (not chosen or all(o.is_addon for o in chosen)):
        return redirect("checkout:confirm", package_id=package.id)
    amount_cents = package.total_for(chosen)
    product_name = f"LexImmigrate {package.tier.name} — {package.application_type.name}"
    if chosen:
        product_name += " (" + ", ".join(o.code for o in chosen) + ")"

    if request.method == "POST":
        payment = Payment.objects.create(
            user=request.user,
            package=package,
            amount_cents=amount_cents,
            currency=package.currency,
        )
        payment.options.set(chosen)
        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[{
                "price_data": {
                    "currency": package.currency.lower(),
                    "unit_amount": amount_cents,
                    "product_data": {"name": product_name},
                },
                "quantity": 1,
            }],
            customer_email=request.user.email,
            client_reference_id=str(payment.id),
            metadata={"payment_id": str(payment.id)},
            success_url=request.build_absolute_uri(reverse("checkout:success"))
                        + "?session_id={CHECKOUT_SESSION_ID}",
            cancel_url=request.build_absolute_uri(reverse("checkout:pay")),
        )
        payment.stripe_checkout_session_id = session.id
        payment.save(update_fields=["stripe_checkout_session_id"])
        return redirect(session.url, permanent=False)

    return render(request, "checkout/pay.html", {
        "package": package,
        "chosen": chosen,
        "total_display": f"${amount_cents / 100:,.0f}",
    })


@login_required
def success(request):
    """Post-Stripe landing. Reads (never writes) payment state — the webhook is
    the source of truth, and may land a second or two after the redirect."""
    session_id = request.GET.get("session_id", "")
    payment = (
        Payment.objects
        .select_related("package__tier", "package__application_type", "case")
        .filter(user=request.user, stripe_checkout_session_id=session_id)
        .first()
    )
    if not payment:
        return redirect("checkout:packages")

    paid = payment.status == Payment.Status.PAID
    if paid:
        # Funnel complete: downstream session state is no longer needed.
        for key in (CHECKOUT_KEY, HELP_SENT_KEY):
            request.session.pop(key, None)
        # Open the portal on the case that was just bought.
        if payment.case_id:
            from cases.selection import set_current_case
            set_current_case(request, payment.case)

    return render(request, "checkout/success.html", {"payment": payment, "paid": paid})


@login_required
def done(request):
    return redirect("portal:dashboard")


# --- webhook (source of truth) ----------------------------------------------

@csrf_exempt
def stripe_webhook(request):
    payload = request.body
    sig_header = request.META.get("HTTP_STRIPE_SIGNATURE", "")
    if not settings.STRIPE_WEBHOOK_SECRET:
        # Without the secret anyone could forge a "paid" event. Refuse.
        logger.error("Stripe webhook called but STRIPE_WEBHOOK_SECRET is not set.")
        return HttpResponse(status=503)
    try:
        event = stripe.Webhook.construct_event(
            payload, sig_header, settings.STRIPE_WEBHOOK_SECRET
        )
    except ValueError:
        return HttpResponse(status=400)                 # malformed payload
    except stripe.SignatureVerificationError:
        return HttpResponse(status=400)                 # bad/missing signature

    if event["type"] == "checkout.session.completed":
        _fulfill(event["data"]["object"])

    return HttpResponse(status=200)


def _fulfill(session):
    """Mark the Payment paid and create the Case + its steps. Idempotent:
    Stripe retries webhooks, so a second delivery must change nothing."""
    if session["payment_status"] != "paid":
        return
    with transaction.atomic():
        # Lock the row so two deliveries of the same event can't both create a case.
        payment = (
            Payment.objects.select_for_update()
            .filter(stripe_checkout_session_id=session["id"])
            .first()
        )
        if payment is None or payment.status == Payment.Status.PAID:
            return
        total = session.get("amount_total")
        if total is not None and int(total) != payment.amount_cents:
            logger.error("Stripe session %s paid %s, expected %s. Not fulfilled.",
                         session["id"], total, payment.amount_cents)
            return
        _fulfill_locked(payment, session)


def _fulfill_locked(payment, session):

    # An upgrade: the client already has a case and paid the difference to
    # move it up to a higher package.
    if payment.upgrade_for_id:
        with transaction.atomic():
            payment.status = Payment.Status.PAID
            payment.paid_at = timezone.now()
            payment.stripe_payment_intent_id = session["payment_intent"] or ""
            payment.save()
            from cases import services
            services.apply_upgrade(payment.upgrade_for, payment.package)
            from cases.notifications import send_receipt
            send_receipt(payment)
        return

    with transaction.atomic():
        tier = payment.package.tier
        step_templates = WorkflowStepTemplate.objects.filter(
            application_type=payment.package.application_type
        ).order_by("order")
        if tier.included_meetings == 0 and not tier.includes_representation:
            step_templates = step_templates.filter(requires_attorney_meeting=False)
        # Steps that belong to one choice (e.g. the FBI step) only exist for
        # clients who made that choice.
        chosen = list(payment.options.all())
        step_templates = [
            t for t in step_templates
            if t.only_for_option_id is None or t.only_for_option_id in {o.id for o in chosen}
        ]
        case = Case.objects.create(
            client=payment.user,
            package=payment.package,
            application_type=payment.package.application_type,
            current_step=step_templates[0] if step_templates else None,
        )
        CaseStep.objects.bulk_create([
            CaseStep(
                case=case,
                template=t,
                status=CaseStep.Status.AVAILABLE if i == 0 else CaseStep.Status.LOCKED,
            )
            for i, t in enumerate(step_templates)
        ])
        payment.status = Payment.Status.PAID
        payment.paid_at = timezone.now()
        payment.stripe_payment_intent_id = session["payment_intent"] or ""
        payment.case = case
        payment.save()
        case.options.set(chosen)

        from cases.notifications import send_receipt, send_case_started, notify_firm_new_case
        send_receipt(payment)
        send_case_started(case)
        notify_firm_new_case(case)