"""Study program pages. All of them require a citizenship case whose package
includes interview preparation (Enhanced and Full Service). Everyone else is
sent to Study Resources, which shows the official links and what the higher
packages add."""

import random
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from cases.models import Case

from . import rules
from .models import CardProgress, CivicsQuestion, PracticeTest


def has_study_program(case):
    return bool(case and case.application_type.has_study_resources
                and case.package.tier.includes_interview_coaching)


def study_page(view):
    """Login + a case that includes the study program."""
    @login_required
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        from cases.selection import current_case
        case = current_case(request)
        if not case:
            return redirect("accounts:home")
        if not has_study_program(case):
            return redirect("portal:resources")
        request.study_case = case
        return view(request, *args, **kwargs)
    return wrapped


def _questions():
    return CivicsQuestion.objects.filter(edition=rules.EDITION)


def progress_summary(user):
    """Counts for the study home: overall and per section."""
    questions = list(_questions())
    status = dict(CardProgress.objects.filter(user=user, question__in=questions)
                  .values_list("question_id", "status"))
    sections = {}
    for q in questions:
        row = sections.setdefault(q.group, {"name": q.group, "total": 0, "known": 0,
                                             "learning": 0})
        row["total"] += 1
        if status.get(q.id) == CardProgress.Status.KNOWN:
            row["known"] += 1
        elif status.get(q.id) == CardProgress.Status.LEARNING:
            row["learning"] += 1
    for row in sections.values():
        row["pct"] = int(row["known"] / row["total"] * 100) if row["total"] else 0
    total = len(questions)
    known = sum(r["known"] for r in sections.values())
    return {
        "total": total, "known": known,
        "learning": sum(r["learning"] for r in sections.values()),
        "pct": int(known / total * 100) if total else 0,
        "sections": list(sections.values()),
    }


@study_page
def home(request):
    summary = progress_summary(request.user)
    tests = list(PracticeTest.objects.filter(user=request.user, finished_at__isnull=False)[:5])
    unfinished = PracticeTest.objects.filter(user=request.user, finished_at__isnull=True).first()
    return render(request, "study/home.html", {
        "case": request.study_case, "active": "resources",
        "summary": summary, "tests": tests, "unfinished": unfinished,
        "passes": sum(1 for t in PracticeTest.objects.filter(
            user=request.user, finished_at__isnull=False) if t.passed),
        "rules": rules,
    })


@study_page
def cards(request):
    """Flashcards. ?section=<name> studies one section; ?only=learning studies
    the cards marked "still learning"; ?only=starred the 65/20 list."""
    questions = _questions()
    section = request.GET.get("section", "")
    only = request.GET.get("only", "")
    title = "All questions"
    if section:
        from django.db.models import Q
        questions = questions.filter(Q(subsection=section) | Q(subsection="", section=section))
        title = section
    if only == "learning":
        questions = questions.filter(progress__user=request.user,
                                     progress__status=CardProgress.Status.LEARNING)
        title = "Questions you are still learning"
    elif only == "starred":
        questions = questions.filter(is_65_20=True)
        title = "The 65/20 questions"
    questions = list(questions)
    status = dict(CardProgress.objects.filter(user=request.user, question__in=questions)
                  .values_list("question_id", "status"))
    # Cards not yet known come first, so a short session is well spent.
    questions.sort(key=lambda q: (status.get(q.id) == CardProgress.Status.KNOWN, q.number))
    deck = [{"id": q.id, "number": q.number, "text": q.text, "answers": q.answer_list,
             "label": q.answers_label, "changes": q.answer_changes, "note": q.note,
             "status": status.get(q.id, "")}
            for q in questions]
    return render(request, "study/cards.html", {
        "case": request.study_case, "active": "resources",
        "deck": deck, "title": title,
    })


@study_page
@require_POST
def mark(request):
    """Save "I knew it" / "Still learning" for one card."""
    question = get_object_or_404(_questions(), id=request.POST.get("question"))
    right = request.POST.get("right") == "yes"
    progress, _ = CardProgress.objects.get_or_create(
        user=request.user, question=question,
        defaults={"status": CardProgress.Status.LEARNING},
    )
    progress.times_seen += 1
    if right:
        progress.times_right += 1
    progress.status = CardProgress.Status.KNOWN if right else CardProgress.Status.LEARNING
    progress.save()
    return JsonResponse({"ok": True, "status": progress.status})


@study_page
@require_POST
def test_start(request):
    short = request.POST.get("version") == "short"
    pool = _questions().filter(is_65_20=True) if short else _questions()
    ids = list(pool.values_list("id", flat=True))
    asked = rules.ASKED_SHORT if short else rules.ASKED
    if len(ids) < asked:
        return redirect("study:home")
    PracticeTest.objects.filter(user=request.user, finished_at__isnull=True).delete()
    test = PracticeTest.objects.create(
        user=request.user, question_ids=random.sample(ids, asked),
        pass_mark=rules.PASS_MARK_SHORT if short else rules.PASS_MARK,
        short_version=short,
    )
    return redirect("study:test", test.id)


@study_page
def test(request, test_id):
    """One question at a time: reveal the answers, then mark right or wrong."""
    test = get_object_or_404(PracticeTest, id=test_id, user=request.user)
    if test.finished_at:
        return redirect("study:result", test.id)
    current_id = next(i for i in test.question_ids if str(i) not in test.results)

    if request.method == "POST":
        if str(request.POST.get("question")) == str(current_id) and \
                request.POST.get("right") in ("yes", "no"):
            right = request.POST["right"] == "yes"
            test.results[str(current_id)] = right
            progress, _ = CardProgress.objects.get_or_create(
                user=request.user, question_id=current_id,
                defaults={"status": CardProgress.Status.LEARNING},
            )
            progress.times_seen += 1
            progress.times_right += 1 if right else 0
            progress.status = (CardProgress.Status.KNOWN if right
                               else CardProgress.Status.LEARNING)
            progress.save()
            if test.answered >= test.total:
                test.finished_at = timezone.now()
            test.save()
        return redirect("study:test", test.id)

    question = get_object_or_404(CivicsQuestion, id=current_id)
    return render(request, "study/test.html", {
        "case": request.study_case, "active": "resources",
        "test": test, "question": question, "position": test.answered + 1,
        "pct": int(test.answered / test.total * 100),
    })


@study_page
def result(request, test_id):
    test = get_object_or_404(PracticeTest, id=test_id, user=request.user)
    if not test.finished_at:
        return redirect("study:test", test.id)
    by_id = {q.id: q for q in CivicsQuestion.objects.filter(id__in=test.question_ids)}
    missed = [by_id[i] for i in test.question_ids
              if i in by_id and not test.results.get(str(i))]
    return render(request, "study/result.html", {
        "case": request.study_case, "active": "resources", "test": test, "missed": missed,
    })


@study_page
def english(request):
    """Reading, writing and speaking practice. Everything runs in the
    browser; the sentences come from study/english.py."""
    from . import english as content
    return render(request, "study/english.html", {
        "case": request.study_case,
        "active": "resources",
        "tab": request.GET.get("tab", "reading"),
        "english_data": {
            "pairs": [{"read": r, "write": w} for r, w in content.PAIRS],
            "speaking": [{"say": a, "means": b} for a, b in content.SPEAKING],
        },
    })
