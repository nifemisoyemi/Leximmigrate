"""
Which case a client is looking at.

A client can have more than one case (for example a citizenship application
and a DACA renewal). The portal shows one at a time: the one they picked in
the "Your services" switcher, remembered in their session; otherwise their
newest. Every portal page gets its case from current_case(), so a client can
never see a case that is not theirs.
"""

from cases.models import Case

SESSION_KEY = "portal_case_id"


def client_cases(user):
    return (Case.objects
            .select_related("package__tier", "application_type", "current_step")
            .filter(client=user).order_by("-created_at"))


def current_case(request):
    cases = list(client_cases(request.user))
    if not cases:
        return None
    wanted = request.session.get(SESSION_KEY)
    return next((c for c in cases if c.id == wanted), cases[0])


def set_current_case(request, case):
    request.session[SESSION_KEY] = case.id
