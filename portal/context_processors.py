from django.conf import settings

from cases import services
from cases.selection import client_cases, current_case


def packet_status(request):
    """Sidebar state for the case the client is looking at, plus the list of
    their cases for the "Your services" switcher."""
    if not request.user.is_authenticated:
        return {}
    case = current_case(request)
    cases = list(client_cases(request.user)) if case else []
    return {
        "nav_packet_ready": bool(case and services.packet_ready(case)),
        "nav_unread_messages": case.messages.filter(read_at__isnull=True).count() if case else 0,
        "nav_case": case,
        "nav_cases": cases if len(cases) > 1 else [],
        "nav_assistant": getattr(settings, "ASSISTANT_MODE", "off") == "clients",
    }


# Where "← Back" should go when a page was opened from somewhere else.
# Pages are linked with ?from=<key>; only these keys are accepted, so the
# link can never point off the site.
BACK_PLACES = {
    "packages": ("portal:account", "?tab=services", "Back to services and payments"),
    "account": ("portal:account", "", "Back to account settings"),
    "dashboard": ("portal:dashboard", "", "Back to your case"),
    "resources": ("portal:resources", "", "Back to study materials"),
    "appointments": ("portal:appointments", "", "Back to appointments"),
    "messages": ("portal:messages", "", "Back to messages"),
    "help": ("portal:help", "", "Back to help"),
    "finish": ("portal:finish", "", "Back to your result"),
}


def back_link(request):
    from django.urls import NoReverseMatch, reverse
    key = request.GET.get("from", "")
    place = BACK_PLACES.get(key)
    if not place:
        return {}
    name, query, label = place
    try:
        url = reverse(name) + query
    except NoReverseMatch:
        return {}
    return {"back": {"url": url, "label": label, "key": key}}
