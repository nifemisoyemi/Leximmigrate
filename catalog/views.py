from django.shortcuts import get_object_or_404, render

from .models import ApplicationType, Package


def _public_applications():
    """Active applications that have a URL slug (so they have public pages)."""
    return ApplicationType.objects.filter(is_active=True).exclude(slug="").order_by("order")


def _packages_for(app):
    return (
        Package.objects
        .filter(application_type=app, is_active=True)
        .select_related("tier", "application_type")
        .order_by("tier__level")
    )


def home(request):
    applications = list(_public_applications())
    # The home page's package section shows the first application's packages
    # (citizenship). Every application's packages are on its own page.
    featured = next((a for a in applications if a.code == "N-400"), None) or (
        applications[0] if applications else None
    )
    packages = _packages_for(featured) if featured else Package.objects.none()
    return render(request, "home.html", {
        "packages": packages,
        "applications": applications,
        "featured_application": featured,
    })


def applications(request):
    """Public list of everything LexImmigrate helps with."""
    return render(request, "applications/list.html", {
        "applications": _public_applications(),
    })


def application_detail(request, slug):
    """One application: who it is for, how it works, and its packages."""
    app = get_object_or_404(ApplicationType, slug=slug, is_active=True)
    return render(request, "applications/detail.html", {
        "app": app,
        "steps": app.step_templates.order_by("order"),
        "packages": list(_packages_for(app)),
        "other_applications": [a for a in _public_applications() if a.pk != app.pk],
    })
