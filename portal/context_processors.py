from cases import services
from cases.models import Case

def packet_status(request):
    if not request.user.is_authenticated:
        return {}
    case = Case.objects.filter(client=request.user).order_by("-created_at").first()
    return {
        "nav_packet_ready": bool(case and services.packet_ready(case)),
        "nav_unread_messages": case.messages.filter(read_at__isnull=True).count() if case else 0,
    }