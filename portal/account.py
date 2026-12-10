"""Account settings for clients: their details, password, services and
payments, and a way to ask for the account to be closed.

Closing an account is a request to the firm, not an instant delete: a law
firm has to keep client files for a set time, so a person reviews it."""

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render

from cases import services
from cases.models import Payment
from cases.selection import client_cases, current_case


class DetailsForm(forms.Form):
    first_name = forms.CharField(max_length=150, label="First name")
    last_name = forms.CharField(max_length=150, label="Last name")
    email = forms.EmailField(label="Email")
    phone = forms.CharField(max_length=32, required=False, label="Phone")
    wants_reminders = forms.BooleanField(required=False)
    # Filled in by the "Confirm it's you" pop-up when the email changes.
    current_password = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_email(self):
        email = self.cleaned_data["email"].lower().strip()
        User = get_user_model()
        if (email != self.user.email.lower()
                and User.objects.filter(username__iexact=email).exclude(pk=self.user.pk).exists()):
            raise forms.ValidationError("Another account already uses this email.")
        return email

    def clean(self):
        data = super().clean()
        email = data.get("email")
        if email and email != self.user.email.lower():
            if not self.user.check_password(data.get("current_password") or ""):
                self.add_error("current_password",
                               "To change your email, type your password. It keeps your account safe.")
        return data


class ClosingForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={"rows": 3}), required=False,
                             max_length=1000, label="Anything you'd like us to know? (optional)")
    confirm = forms.BooleanField(label="I understand my portal access will end once this is done.")


@login_required
def account(request):
    case = current_case(request)
    if not case:
        return redirect("accounts:home")
    user = request.user
    details = DetailsForm(user=user, initial={
        "first_name": user.first_name, "last_name": user.last_name,
        "email": user.email, "phone": user.phone, "wants_reminders": user.wants_reminders})
    password = PasswordChangeForm(user)
    closing = ClosingForm()

    if request.method == "POST":
        action = request.POST.get("action")
        if action == "details":
            details = DetailsForm(request.POST, user=user)
            if details.is_valid():
                old_email = user.email
                data = details.cleaned_data
                user.first_name, user.last_name = data["first_name"], data["last_name"]
                user.phone = data["phone"]
                user.wants_reminders = data["wants_reminders"]
                user.email = user.username = data["email"]
                user.save()
                if old_email.lower() != user.email:
                    from cases.notifications import send_email_changed
                    send_email_changed(user, old_email)
                messages.success(request, "Your details are saved.")
                return redirect("portal:account")
        elif action == "password":
            password = PasswordChangeForm(user, request.POST)
            if password.is_valid():
                password.save()
                update_session_auth_hash(request, password.user)   # stay logged in
                messages.success(request, "Your password is changed.")
                return redirect("portal:account")
        elif action == "close":
            closing = ClosingForm(request.POST)
            if closing.is_valid():
                from cases.notifications import notify_firm_close_request
                notify_firm_close_request(user, closing.cleaned_data["reason"])
                messages.success(request, "We got your request. Someone from our team will "
                                          "contact you within 1 to 3 business days to confirm.")
                return redirect("portal:account")

    rows = []
    for c in client_cases(user):
        rows.append({"case": c, "can_upgrade": bool(services.upgrade_options(c))})
    payments = (Payment.objects.filter(user=user, status=Payment.Status.PAID)
                .select_related("package__tier", "package__application_type")
                .order_by("-paid_at"))

    return render(request, "portal/account.html", {
        "case": case, "active": "account",
        "details": details, "password": password, "closing": closing,
        "services": rows, "payments": payments,
        "section": request.GET.get("tab") or ("password" if password.errors else
                                              "close" if closing.errors else "details"),
    })


@login_required
def receipt(request, payment_id):
    """Download a receipt PDF. Clients only see their own paid payments."""
    from cases.receipts import build_receipt_pdf, receipt_number
    payment = Payment.objects.filter(id=payment_id, user=request.user,
                                     status=Payment.Status.PAID).first()
    if not payment:
        raise Http404
    pdf = build_receipt_pdf(payment)
    if not pdf:
        raise Http404
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="LexImmigrate-receipt-{receipt_number(payment)}.pdf"'
    return response


def reminders_off(request, token):
    """The link at the bottom of every reminder. Works without logging in.
    Asks first (a button), so email scanners that open links don't turn
    reminders off by accident."""
    from cases.reminders import user_from_token
    User = get_user_model()
    user_id = user_from_token(token)
    user = User.objects.filter(pk=user_id).first() if user_id else None
    if not user:
        raise Http404
    done = False
    if request.method == "POST":
        user.wants_reminders = False
        user.save(update_fields=["wants_reminders"])
        done = True
    return render(request, "portal/reminders_off.html", {"done": done, "first_name": user.first_name})
