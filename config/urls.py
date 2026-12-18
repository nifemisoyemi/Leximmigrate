"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from portal import account as portal_account
from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from checkout.views import stripe_webhook
from cases.files import document_file
from accounts.forms import (ThrottledAdminAuthenticationForm, ThrottledAuthenticationForm,
                            ThrottledPasswordResetForm)
from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView
from django.contrib.auth import views as auth_views
from catalog import views as catalog_views
from portal import account as portal_account
from django.conf import settings

# The staff admin uses the same rate-limited login form.
admin.site.login_form = ThrottledAdminAuthenticationForm

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("eligibility/", include("quiz.urls")),
    path("packages/", include("checkout.urls")),
    path("account/login/", auth_views.LoginView.as_view(
        redirect_authenticated_user=True, authentication_form=ThrottledAuthenticationForm), name="login"),
    path("account/password_reset/", auth_views.PasswordResetView.as_view(
        form_class=ThrottledPasswordResetForm), name="password_reset"),
    path("account/", include("accounts.urls")),
    path("account/", include("django.contrib.auth.urls")),
    path("", catalog_views.home, name="home"),
    path("applications/", catalog_views.applications, name="applications"),
    path("applications/<slug:slug>/", catalog_views.application_detail, name="application_detail"),
    path("privacy/", TemplateView.as_view(template_name="legal/privacy.html"), name="legal_privacy"),
    path("terms/", TemplateView.as_view(template_name="legal/terms.html"), name="legal_terms"),
    path("attorney-client-notice/", TemplateView.as_view(template_name="legal/attorney_client_notice.html"), name="legal_notice"),
    path("faq/", TemplateView.as_view(template_name="faq.html"), name="faq"),
    path("stripe/webhook/", stripe_webhook, name="stripe_webhook"),
    # Client documents: only through this checked view, never as public files.
    path("files/<int:doc_id>/", document_file, name="document_file"),
    path("reminders/off/<str:token>/", portal_account.reminders_off, name="reminders_off"),
    path("", include("assistant.urls")),
    path("staff/", include("staff.urls")),
    path("portal/study/", include("study.urls")),
    path("portal/", include("portal.urls")),
]

# Uploaded files are NOT served from MEDIA_URL, not even while developing:
# documents go through cases.files.document_file, which checks who is asking.
