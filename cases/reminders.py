"""
cases/reminders.py — gentle "your next step is waiting" emails.

Run once a day (cron on the server):  python manage.py send_reminders

Rules, so reminders never feel like spam:
  - only when the client's own step is waiting (never while the firm is
    reviewing or doing a step), and the case is not finished
  - only after WAIT_DAYS with no activity from the client
  - at most one every GAP_DAYS, and at most MAX_PER_STEP for the same step;
    when the client moves on, the count starts again
  - never to clients who turned reminders off (Account settings, or the
    link at the bottom of every reminder)
"""

from datetime import timedelta

from django.core import signing
from django.db.models import Max
from django.urls import reverse
from django.utils import timezone

from . import services
from .models import Case, CaseStep

WAIT_DAYS = 5
GAP_DAYS = 7
MAX_PER_STEP = 3
SALT = "lex-reminders-off"


def unsubscribe_token(user):
    return signing.dumps(user.pk, salt=SALT)


def user_from_token(token):
    try:
        return signing.loads(token, salt=SALT)
    except signing.BadSignature:
        return None


def _waiting_step(case):
    """The client's own open step, or None if nothing is waiting on them."""
    if case.status in (Case.Status.PENDING_REVIEW, Case.Status.CLOSED) or case.outcome:
        return None
    for step in case.steps.select_related("template").order_by("template__order"):
        if step.status in (CaseStep.Status.AVAILABLE, CaseStep.Status.IN_PROGRESS):
            if services.is_firm_step(case, step):
                return None
            return step
    return None


def _last_activity(case):
    times = [case.last_activity_at, case.created_at, case.client.last_login]
    times.append(case.documents.aggregate(t=Max("uploaded_at"))["t"])
    times.append(case.steps.aggregate(t=Max("completed_at"))["t"])
    return max(t for t in times if t)


def due(case, now=None):
    """The step to remind about, or None."""
    now = now or timezone.now()
    client = case.client
    if not client.is_active or not client.wants_reminders:
        return None
    step = _waiting_step(case)
    if not step:
        return None
    if now - _last_activity(case) < timedelta(days=WAIT_DAYS):
        return None
    same_step = case.reminder_step_id == step.template_id
    if same_step and case.reminders_sent >= MAX_PER_STEP:
        return None
    if case.last_reminder_at and now - case.last_reminder_at < timedelta(days=GAP_DAYS):
        return None
    return step


def send_due_reminders(now=None, dry_run=False):
    """Send every reminder that is due. Returns how many (would have) gone out."""
    from django.conf import settings
    from .notifications import send_step_reminder
    now = now or timezone.now()
    sent = 0
    for case in Case.objects.select_related("client", "package__tier", "application_type"):
        step = due(case, now)
        if not step:
            continue
        sent += 1
        if dry_run:
            continue
        url = settings.SITE_URL + reverse("reminders_off", args=[unsubscribe_token(case.client)])
        send_step_reminder(case, step, url)
        same_step = case.reminder_step_id == step.template_id
        Case.objects.filter(pk=case.pk).update(
            reminder_step=step.template,
            reminders_sent=(case.reminders_sent + 1) if same_step else 1,
            last_reminder_at=now,
        )
    return sent
