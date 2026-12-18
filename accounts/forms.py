from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


class RegistrationForm(UserCreationForm):
    """Email-first registration. Username is set to the email behind the scenes;
    clients never see or choose a username."""

    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField()
    phone = forms.CharField(max_length=32)

    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "phone")

    def clean_email(self):
        email = self.cleaned_data["email"].lower().strip()
        if User.objects.filter(username__iexact=email).exists():
            raise forms.ValidationError(
                "An account with this email already exists. Try logging in instead."
            )
        return email

    def save(self, commit=True):
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.username = self.cleaned_data["email"]     # email IS the username
        user.role = User.Role.CLIENT
        if commit:
            user.save()
        return user

# --- Rate-limited login and password reset ----------------------------------
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm  # noqa: E402

from config.security import client_ip, count, reset, throttle, too_many  # noqa: E402

LOGIN_WINDOW = 15 * 60          # seconds
LOGIN_PER_ACCOUNT = 5           # wrong passwords for one email, per window
LOGIN_PER_IP = 20               # wrong passwords from one address, per window
LOCKED_MESSAGE = ("Too many sign-in attempts. For your security, please wait 15 minutes "
                  "and try again, or reset your password.")


class ThrottleLoginMixin:
    """Adds a limit on wrong guesses per email and per IP address to a login
    form. The same message is shown whether or not the email exists."""

    def clean(self):
        username = (self.data.get("username") or "").strip().lower()
        ip = client_ip(self.request) if self.request else "unknown"
        if too_many("login-user", username, LOGIN_PER_ACCOUNT) or too_many("login-ip", ip, LOGIN_PER_IP):
            raise forms.ValidationError(LOCKED_MESSAGE, code="throttled")
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            count("login-user", username, LOGIN_WINDOW)
            count("login-ip", ip, LOGIN_WINDOW)
            raise
        reset("login-user", username)
        return cleaned


class ThrottledAuthenticationForm(ThrottleLoginMixin, AuthenticationForm):
    """The client login form."""

    error_messages = {
        **AuthenticationForm.error_messages,
        "invalid_login": "Your email and password didn't match. Please try again.",
    }


from django.contrib.admin.forms import AdminAuthenticationForm  # noqa: E402


class ThrottledAdminAuthenticationForm(ThrottleLoginMixin, AdminAuthenticationForm):
    """The staff admin login: same limits, and still staff-only."""


class ThrottledPasswordResetForm(PasswordResetForm):
    """At most 3 reset emails per address and 10 per IP an hour, so the form
    can't be used to flood someone's inbox. Always looks the same to the
    visitor, so it never reveals whether an email has an account."""

    request = None

    def save(self, *args, request=None, **kwargs):
        email = (self.cleaned_data.get("email") or "").lower()
        ip = client_ip(request) if request else "unknown"
        if not throttle("reset-email", email, 3, 3600) or not throttle("reset-ip", ip, 10, 3600):
            return   # silently skip; the page still says "check your email"
        return super().save(*args, request=request, **kwargs)
