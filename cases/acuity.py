"""
cases/acuity.py — reads a client's upcoming appointments from Acuity Scheduling.

Booking itself happens in Acuity's embedded scheduling page. This file only
READS, so the portal can show "Your next appointment" with a link to
reschedule or cancel. Same rules as monday.py and notifications.py: it never
raises, and the site works the same when Acuity is slow, down, or not set up.

Setup: put the firm's Acuity "User ID" and "API Key" (Acuity → Integrations →
API) in .env as ACUITY_USER_ID and ACUITY_API_KEY. Without them, nothing is
requested and the portal simply shows no appointment list.

Appointments are matched by the client's email address, so a meeting booked
under a different email will not appear.
"""

import logging
from datetime import datetime, timedelta

import requests
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

API_URL = "https://acuityscheduling.com/api/v1/appointments"
CACHE_SECONDS = 60


def configured():
    return bool(getattr(settings, "ACUITY_USER_ID", "") and getattr(settings, "ACUITY_API_KEY", ""))


def _parse(value):
    """Acuity sends times like 2026-12-09T14:00:00-0600."""
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(value, fmt)
        except (TypeError, ValueError):
            continue
    return None


def upcoming_for(email):
    """The client's future, not-canceled appointments, soonest first.
    Each is a dict: when (datetime), type, with, manage_url."""
    if not configured() or not email:
        return []
    key = f"acuity:upcoming:{email.lower()}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    found = []
    try:
        response = requests.get(
            API_URL,
            params={"email": email, "minDate": timezone.localdate().isoformat(),
                    "canceled": "false", "max": 20, "direction": "ASC"},
            auth=(str(settings.ACUITY_USER_ID), settings.ACUITY_API_KEY),
            timeout=6,
        )
        response.raise_for_status()
        now = timezone.now()
        for row in response.json():
            when = _parse(row.get("datetime"))
            if not when or when < now or row.get("canceled"):
                continue
            if (row.get("email") or "").lower() != email.lower():
                continue                      # belt and braces: only this client's
            found.append({
                "when": when,
                "type": row.get("type") or "Appointment",
                "with": row.get("calendar") or "",
                "manage_url": row.get("confirmationPage") or "",
            })
        found.sort(key=lambda a: a["when"])
    except Exception:
        logger.exception("Could not read Acuity appointments")
        return []                             # not cached: try again next time
    cache.set(key, found, CACHE_SECONDS)
    return found


# --- Meetings that count against the package -----------------------------------

def _fetch_all(email):
    """Every not-canceled appointment for this email, past and future.
    Returns None if Acuity could not be reached (so nothing is changed)."""
    key = f"acuity:all:{email.lower()}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    try:
        response = requests.get(
            API_URL,
            params={"email": email, "canceled": "false", "max": 100, "direction": "ASC"},
            auth=(str(settings.ACUITY_USER_ID), settings.ACUITY_API_KEY),
            timeout=6,
        )
        if response.status_code == 403:
            # Acuity only allows its API on the Premium plan.
            logger.warning("Acuity refused the API request (403): the plan does not include API access")
            return None
        response.raise_for_status()
        rows = [r for r in response.json()
                if (r.get("email") or "").lower() == email.lower() and not r.get("canceled")]
    except Exception:
        logger.exception("Could not read Acuity appointments")
        return None
    cache.set(key, rows, CACHE_SECONDS)
    return rows


def _counts_as_meeting(row):
    """If ACUITY_MEETING_TYPE_IDS is set (comma-separated appointment type
    IDs), only those types count as attorney meetings."""
    allowed = [x.strip() for x in str(getattr(settings, "ACUITY_MEETING_TYPE_IDS", "")).split(",") if x.strip()]
    return not allowed or str(row.get("appointmentTypeID")) in allowed


def sync_meetings(case):
    """Bring the client's bookings in from Acuity and return this service's
    meetings (not canceled), oldest first.

    A booking that is new to us is linked to `case`, the service the client
    is looking at, as long as it was booked after that service was bought.
    Bookings we already know keep their service. A booking that no longer
    comes back from Acuity was canceled."""
    from .models import AttorneyMeeting

    email = case.client.email
    if configured() and email:
        rows = _fetch_all(email)
        if rows is not None:
            seen = set()
            for row in rows:
                if not _counts_as_meeting(row):
                    continue
                acuity_id = str(row.get("id") or "")
                when = _parse(row.get("datetime"))
                if not acuity_id or not when:
                    continue
                seen.add(acuity_id)
                fields = {
                    "starts_at": when,
                    "kind": (row.get("type") or "")[:200],
                    "with_name": (row.get("calendar") or "")[:200],
                    "manage_url": (row.get("confirmationPage") or "")[:500],
                    "canceled": False,
                }
                existing = AttorneyMeeting.objects.filter(acuity_id=acuity_id).first()
                if existing:
                    if existing.case.client_id == case.client_id:
                        AttorneyMeeting.objects.filter(pk=existing.pk).update(**fields)
                    continue
                booked = _parse(row.get("datetimeCreated")) or when
                # (a few minutes of slack for clock differences between servers)
                if booked >= case.created_at - timedelta(minutes=10):
                    AttorneyMeeting.objects.create(case=case, acuity_id=acuity_id, **fields)
            (AttorneyMeeting.objects
             .filter(case__client=case.client, canceled=False)
             .exclude(acuity_id__in=seen)
             .update(canceled=True))
    return list(case.meetings.filter(canceled=False))


def meeting_summary(case):
    """What the Appointments page and the meeting step show."""
    meetings = sync_meetings(case)
    now = timezone.now()
    included = case.package.tier.included_meetings or 0
    used = len(meetings)
    return {
        "included": included,
        "used": used,
        "remaining": max(included - used, 0),
        "remaining_range": range(max(included - used, 0)),
        "upcoming": [m for m in meetings if m.starts_at >= now],
        "past": [m for m in meetings if m.starts_at < now],
        "all": meetings,
        "connected": configured(),
    }
