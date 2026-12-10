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
from django.contrib import admin
from django.urls import path, include
from django.views.generic import TemplateView
from django.contrib.auth import views as auth_views
from catalog import views as catalog_views
from portal import account as portal_account
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('admin/', admin.site.urls),
    path("eligibility/", include("quiz.urls")),
    path("packages/", include("checkout.urls")),
    path("account/login/", auth_views.LoginView.as_view(redirect_authenticated_user=True), name="login"),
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
    path("reminders/off/<str:token>/", portal_account.reminders_off, name="reminders_off"),
    path("", include("assistant.urls")),
    path("staff/", include("staff.urls")),
    path("portal/study/", include("study.urls")),
    path("portal/", include("portal.urls")),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
