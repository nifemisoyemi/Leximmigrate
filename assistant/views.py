from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render

from cases.models import Case
from cases.selection import current_case

from . import brain
from .models import Exchange


@login_required
def ask(request):
    """The client's own page: ask a question about their case and the portal."""
    if not brain.enabled_for(request.user) or request.user.is_staff and not request.user.cases.exists():
        raise Http404()
    case = current_case(request)
    if not case:
        return redirect("accounts:home")
    if request.method == "POST":
        brain.answer_and_record(request.user, case, request.POST.get("question", ""))
        return redirect("assistant:ask")
    exchanges = list(Exchange.objects.filter(user=request.user, case=case, by_staff=False)[:20])
    exchanges.reverse()
    return render(request, "assistant/ask.html", {
        "case": case, "active": "assistant", "exchanges": exchanges,
    })


@login_required
def staff_test(request):
    """Staff: try the assistant as if you were a given client, read what it has
    told people, and mark answers good or not good."""
    if not request.user.is_staff:
        raise Http404()
    cases = list(Case.objects.select_related("client", "application_type", "package__tier")
                 .order_by("-created_at")[:40])
    if request.method == "POST":
        if request.POST.get("action") == "rate":
            exchange = get_object_or_404(Exchange, id=request.POST.get("exchange"))
            exchange.is_good = request.POST.get("good") == "yes"
            exchange.save(update_fields=["is_good"])
        else:
            case = get_object_or_404(Case, id=request.POST.get("case"))
            brain.answer_and_record(request.user, case, request.POST.get("question", ""), by_staff=True)
            request.session["assistant_test_case"] = case.id
        return redirect("assistant:staff_test")
    chosen = request.session.get("assistant_test_case")
    return render(request, "assistant/staff_test.html", {
        "cases": cases,
        "chosen": chosen if any(c.id == chosen for c in cases) else (cases[0].id if cases else None),
        "exchanges": Exchange.objects.select_related("case__application_type", "case__package__tier",
                                                     "user")[:30],
        "mode": brain.settings.ASSISTANT_MODE,
        "has_key": bool(brain.settings.ANTHROPIC_API_KEY),
    })
