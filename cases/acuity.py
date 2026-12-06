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
from datetime import datetime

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
