from django.conf import settings
from django.core.mail import send_mail
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from catalog.models import ApplicationType, Package, Question, QuestionOption, Questionnaire, Tier
from cases.models import Lead

from .forms import ContactForm
from cases.monday import REASON_NOT_ELIGIBLE, push_lead

# Everything the quiz needs between requests lives in the session under this key.
SESSION_KEY = "quiz"
LEAD_KEY = "quiz_lead"


# The application a quiz belongs to when the session doesn't say (sessions
# started before there was more than one application).
DEFAULT_APP_CODE = "N-400"


def _app_code(state):
    return (state or {}).get("app") or DEFAULT_APP_CODE


def _application(state):
    return ApplicationType.objects.filter(code=_app_code(state)).first()


def _active_questionnaire(app_code=DEFAULT_APP_CODE):
    return (
        Questionnaire.objects
        .filter(application_type__code=app_code, is_active=True)
        .order_by("-version")
        .first()
    )


def available_applications():
    """Applications a visitor can start: active, with a URL slug and an active
    set of eligibility questions."""
    return [
        app for app in ApplicationType.objects.filter(is_active=True).exclude(slug="")
        if app.questionnaires.filter(is_active=True).exists()
    ]


def _fresh_state(app_code=DEFAULT_APP_CODE):
    return {
        "app": app_code,      # which application this quiz is for (its code)
        "answers": {},        # {question_id: value}
        "flag_score": 0,      # sum of flag_strength for flagged answers
        "base_level": None,   # tier level from the preference question
        "disqualified": False,
        "stop_reason": "",
        "current_id": None,
        "history": [],
        # Every answer the visitor has given, kept even after they go Back,
        # ONLY so the question can show their earlier choice already selected.
        # Never used for eligibility or the recommendation (that is `answers`).
        "remembered": {},
        # The question whose answer ended the quiz (so it can be changed).
        "stop_question_id": None,
    }

def _has_result(request):
    lead_id = request.session.get(LEAD_KEY)
    return bool(lead_id) and Lead.objects.filter(id=lead_id, likely_eligible=True).exists()


def start(request):
    """“Start here”: the visitor picks what they need help with."""
    return render(request, "quiz/choose.html", {
        "applications": available_applications(),
        "has_result": _has_result(request),
    })


def intro(request, slug):
    """What to expect before the eligibility questions for one application."""
    app = get_object_or_404(ApplicationType, slug=slug, is_active=True)
    return render(request, "quiz/intro.html", {
        "app": app,
        "has_result": _has_result(request),
    })


def begin(request, slug=None):
    """Reset state and jump to the first question. Without a slug (the older
    link), this starts the default application."""
    if slug:
        app = get_object_or_404(ApplicationType, slug=slug, is_active=True)
        app_code = app.code
    else:
        app_code = DEFAULT_APP_CODE

    # Reset the funnel FIRST — retaking invalidates everything downstream,
    # unconditionally, even if the questionnaire is temporarily unavailable.
    request.session.pop(LEAD_KEY, None)
    request.session.pop(SESSION_KEY + "_followup_done", None)
    request.session.pop("checkout", None)
    request.session.pop("checkout_help_sent", None)

    questionnaire = _active_questionnaire(app_code)
    if not questionnaire:
        request.session.pop(SESSION_KEY, None)   # no stale quiz state either
        return HttpResponse("The eligibility check isn't available yet. (Run the seed commands.)")

    first = questionnaire.questions.first()
    state = _fresh_state(app_code)
    state["current_id"] = first.id if first else None
    request.session[SESSION_KEY] = state

    return redirect("quiz:question") if first else redirect("quiz:contact")


def question(request):
    state = request.session.get(SESSION_KEY)
    if not state:
        return redirect("quiz:start")

    # The visitor used the browser's Back button and answered an EARLIER
    # question again (every question form carries its own question id). Rewind
    # the quiz to that question first, so the new answer replaces the old one.
    if request.method == "POST":
        _rewind_to(state, request.POST.get("question_id"))
    elif not state.get("current_id"):
        # They came BACK to the questions after the quiz ended (most browsers
        # reload the page on Back). Reopen the question they were last on:
        # the one that stopped the quiz, or else the final question.
        reopen = state.get("stop_question_id") if state.get("disqualified") else (
            state["history"][-1] if state.get("history") else None)
        if reopen and _rewind_to(state, reopen):
            request.session.pop(SESSION_KEY + "_followup_done", None)
            request.session[SESSION_KEY] = state

    if not state.get("current_id"):
        return redirect("quiz:contact")

    current = Question.objects.filter(id=state["current_id"]).first()
    if not current:
        return redirect("quiz:contact")

    if request.method == "POST":
        next_q = _handle_answer(request, current, state)
        # A disqualifying answer sends us straight to the result page.
        if state["disqualified"]:
            state["stop_question_id"] = current.id
            state["current_id"] = None
            request.session[SESSION_KEY] = state
            return redirect("quiz:result")

        if next_q is None or next_q.id != current.id:      # don't log invalid re-renders
            state.setdefault("history", []).append(current.id)
        state["current_id"] = next_q.id if next_q else None
        request.session[SESSION_KEY] = state
        return redirect("quiz:question") if next_q else redirect("quiz:contact")

    return render(request, "quiz/question.html", {
        "question": current,
        "progress": _progress(current, state),
        "has_back": bool(state.get("history")),
        "app": _application(state),
        # The value they chose last time they saw this question, if any.
        "selected": state.get("remembered", {}).get(str(current.id)),
    })


def _handle_answer(request, current, state):
    """Record the answer, apply its effects, and return the next Question (or None)."""
    remembered = state.setdefault("remembered", {})
    if current.kind == Question.Kind.TEXT:
        state["answers"][str(current.id)] = request.POST.get("answer", "").strip()
        remembered[str(current.id)] = state["answers"][str(current.id)]
        return _next_in_order(current)

    option = current.options.filter(id=request.POST.get("option")).first()
    if not option:
        return current  # no/invalid choice — stay on this question

    state["answers"][str(current.id)] = option.value
    remembered[str(current.id)] = option.value

    if option.is_flag:
        state["flag_score"] += option.flag_strength
    if option.recommends_tier_id:
        state["base_level"] = max(state["base_level"] or 0, option.recommends_tier.level)
    if option.is_disqualifying:
        state["disqualified"] = True
        state["stop_reason"] = option.stop_message or "Based on your answers, you don't meet one of the requirements yet."
        return None

    return option.skip_to or _next_in_order(current)

def _recompute(state):
    """Rebuild flag/tier state from surviving answers (after a Back)."""
    state["flag_score"] = 0
    state["base_level"] = None
    for qid, value in state["answers"].items():
        opt = QuestionOption.objects.filter(question_id=qid, value=value).select_related("recommends_tier").first()
        if not opt:
            continue
        if opt.is_flag:
            state["flag_score"] += opt.flag_strength
        if opt.recommends_tier_id:
            state["base_level"] = max(state["base_level"] or 0, opt.recommends_tier.level)


def back(request):
    state = request.session.get(SESSION_KEY)
    if not state or not state.get("history"):
        return redirect("quiz:question")
    prev_id = state["history"].pop()
    state["answers"].pop(str(prev_id), None)
    state["current_id"] = prev_id
    _recompute(state)
    request.session[SESSION_KEY] = state
    return redirect("quiz:question")


def _rewind_to(state, question_id):
    """Move the quiz back to an earlier question so it can be answered again.
    Handles two cases:
      - the question whose answer ended the quiz ("not eligible"), and
      - any question already answered (the visitor pressed the browser's Back).
    Does nothing if `question_id` is the current question or isn't recognized."""
    try:
        question_id = int(question_id)
    except (TypeError, ValueError):
        return False
    if question_id == state.get("current_id"):
        return False

    history = state.setdefault("history", [])
    if state.get("disqualified") and question_id == state.get("stop_question_id"):
        pass                                  # un-stop; history is already right
    elif question_id in history:
        # Drop that question and everything answered after it.
        dropped = history[history.index(question_id):]
        del history[history.index(question_id):]
        for dropped_id in dropped:
            state["answers"].pop(str(dropped_id), None)
        if state.get("current_id"):
            state["answers"].pop(str(state["current_id"]), None)
    else:
        return False

    if state.get("stop_question_id"):
        state["answers"].pop(str(state["stop_question_id"]), None)
    state["answers"].pop(str(question_id), None)
    state["disqualified"] = False
    state["stop_reason"] = ""
    state["stop_question_id"] = None
    state["current_id"] = question_id
    _recompute(state)
    return True


def change_answer(request):
    """“Change my answer” on the not-eligible page: reopen the question that
    ended the quiz."""
    state = request.session.get(SESSION_KEY)
    if not state:
        return redirect("quiz:start")
    if state.get("disqualified") and _rewind_to(state, state.get("stop_question_id")):
        request.session.pop(SESSION_KEY + "_followup_done", None)
        request.session[SESSION_KEY] = state
        return redirect("quiz:question")
    return redirect("quiz:result")

def _next_in_order(current):
    return (
        Question.objects
        .filter(questionnaire=current.questionnaire, order__gt=current.order)
        .order_by("order")
        .first()
    )


# Questionnaires that branch (one chain of questions is skipped per path) need
# a hand-written map from question order to "question N of M". Keyed by
# application code. Everything else is counted automatically.
BRANCHING_PROGRESS = {
    "N-400": {
        "total": 10,   # 3 shared + 3 in one path + 4 converged
        "steps": {1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 4, 8: 5, 9: 6, 10: 7, 11: 8, 13: 9, 14: 10},
    },
}


def _progress(current, state=None):
    """“Question N of M”, counting the questions a visitor actually sees."""
    branching = BRANCHING_PROGRESS.get(_app_code(state))
    if branching:
        total = branching["total"]
        step = branching["steps"].get(current.order, current.order)
    else:
        questions = Question.objects.filter(questionnaire=current.questionnaire)
        total = questions.count()
        step = questions.filter(order__lte=current.order).count()
    return {
        "current": step,
        "total": total,
        "pct": int(step / total * 100) if total else 0,
    }


def contact(request):
    state = request.session.get(SESSION_KEY)
    if not state:
        return redirect("quiz:start")

    if state.get("disqualified"):
        return redirect("quiz:result")

    if request.user.is_authenticated:
        lead = _create_lead({
            "first_name": request.user.first_name,
            "last_name": request.user.last_name,
            "email": request.user.email,
            "phone": request.user.phone,
        }, state)
        lead.converted_user = request.user
        lead.status = Lead.Status.CONVERTED
        lead.save(update_fields=["converted_user", "status"])
        request.session[LEAD_KEY] = lead.id
        return redirect("quiz:result")

    if state.get("current_id"):
        return redirect("quiz:question")

    if request.method == "POST":
        form = ContactForm(request.POST)
        if form.is_valid():
            lead = _create_lead(form.cleaned_data, state)
            request.session[LEAD_KEY] = lead.id
            return redirect("quiz:result")
    else:
        form = ContactForm()

    return render(request, "quiz/contact.html", {"form": form})


def _recommended_package(state):
    if state.get("disqualified"):
        return None
    base = state.get("base_level")
    if not base:
        # No preference given ("I'm not sure"): start from the package the
        # firm marks as recommended for this application, if there is one.
        marked = (Package.objects
                  .filter(application_type__code=_app_code(state),
                          is_active=True, is_recommended=True)
                  .select_related("tier").first())
        base = marked.tier.level if marked else Tier.Level.DIY
    flags = state.get("flag_score", 0)
    if flags >= 3:
        escalation = Tier.Level.FULL_SERVICE
    elif flags == 2:
        escalation = Tier.Level.ENHANCED
    elif flags == 1:
        escalation = Tier.Level.REVIEW
    else:
        escalation = Tier.Level.DIY
    final_level = max(base, escalation)
    # Not every application sells every tier (I-90 has no Enhanced). Recommend
    # the first package at or above the level we landed on; if there is none
    # that high, the highest one this application has.
    packages = list(
        Package.objects
        .filter(application_type__code=_app_code(state), is_active=True)
        .select_related("tier")
        .order_by("tier__level")
    )
    for package in packages:
        if package.tier.level >= final_level:
            return package
    return packages[-1] if packages else None


def _create_lead(cleaned, state):
    lead = Lead.objects.create(
        first_name=cleaned["first_name"],
        last_name=cleaned["last_name"],
        email=cleaned["email"],
        phone=cleaned.get("phone", ""),
        questionnaire=_active_questionnaire(_app_code(state)),
        answers=state.get("answers", {}),
        likely_eligible=not state.get("disqualified", False),
        recommended_package=_recommended_package(state),
    )
    _notify_firm(lead)
    return lead


def _notify_firm(lead):
    to = getattr(settings, "FIRM_NOTIFICATION_EMAIL", None)
    if not to:
        return
    verdict = "Likely eligible" if lead.likely_eligible else "Not eligible yet"
    rec = lead.recommended_package.tier.name if lead.recommended_package else "—"
    application = (lead.questionnaire.application_type.display_name
                   if lead.questionnaire else "—")
    send_mail(
        subject=f"New LexImmigrate lead: {lead.first_name} {lead.last_name}",
        message=(
            f"{lead.first_name} {lead.last_name}\n"
            f"{lead.email} · {lead.phone}\n\n"
            f"Application: {application}\n"
            f"Result: {verdict}\n"
            f"Recommended package: {rec}\n"
        ),
        from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@leximmigrate.com"),
        recipient_list=[to],
        fail_silently=True,
    )

def followup(request):
    """Optional 'still want to talk?' form on the STOP result page."""
    state = request.session.get(SESSION_KEY)
    if not state or not state.get("disqualified"):
        return redirect("quiz:start")

    if request.method != "POST":
        return redirect("quiz:result")

    form = ContactForm(request.POST)
    if not form.is_valid():
        return render(request, "quiz/result.html", {
            "lead": None,
            "disqualified": True,
            "stop_reason": state.get("stop_reason", ""),
            "followup_form": form,   # re-render with errors
            "app": _application(state),
        })

    lead = _create_lead(form.cleaned_data, state)
    push_lead(lead, REASON_NOT_ELIGIBLE, details=state.get("stop_reason", ""))
    request.session[SESSION_KEY + "_followup_done"] = True
    return redirect("quiz:result")

def result(request):
    state = request.session.get(SESSION_KEY)
    if not state:
        return redirect("quiz:start")

    disqualified = state.get("disqualified", False)

    lead = None
    if not disqualified:
        lead_id = request.session.get(LEAD_KEY)
        if not lead_id:
            return redirect("quiz:start")
        lead = (
            Lead.objects
            .select_related("recommended_package__tier")
            .filter(id=lead_id)
            .first()
        )

    return render(request, "quiz/result.html", {
        "lead": lead,
        "disqualified": disqualified,
        "stop_reason": state.get("stop_reason", ""),
        "followup_form": ContactForm(),
        "followup_done": request.session.get(SESSION_KEY + "_followup_done", False),
        "app": _application(state),
        "can_change_answer": disqualified and bool(state.get("stop_question_id")),
    })