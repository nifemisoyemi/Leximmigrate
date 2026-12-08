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
