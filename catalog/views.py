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
    """The home page is about every service, not one: it lists the
    applications, and each links to its own page (with its own prices)."""
    return render(request, "home.html", {"applications": list(_public_applications())})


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
        "forms": app.official_forms.filter(is_active=True).order_by("order"),
        "packages": list(_packages_for(app)),
        "other_applications": [a for a in _public_applications() if a.pk != app.pk],
    })
