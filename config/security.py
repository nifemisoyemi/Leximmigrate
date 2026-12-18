"""
config/security.py — site-wide protections that aren't a single view's job.

1. Rate limits (throttle / too_many): slow down password guessing, sign-up
   spam and fake leads. Counts live in the database cache, so every gunicorn
   worker sees the same numbers. Run `python manage.py createcachetable`
   once per server (deploy.sh does it).

2. SecurityHeadersMiddleware: a Content-Security-Policy (what the browser
   may load), a Permissions-Policy (no camera, microphone, location) and a
   few other headers on every response.
"""

from django.conf import settings
from django.core.cache import cache


# --- Who is asking ------------------------------------------------------------
def client_ip(request):
    """The visitor's IP. nginx sets X-Real-IP (from Cloudflare's
    CF-Connecting-IP); locally there is no proxy, so use REMOTE_ADDR."""
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "unknown").strip()


# --- Rate limits --------------------------------------------------------------
def _key(scope, ident):
    return f"rl:{scope}:{str(ident).lower()[:200]}"


def too_many(scope, ident, limit):
    """True if `ident` has already used up `limit` attempts in this scope."""
    return cache.get(_key(scope, ident), 0) >= limit


def count(scope, ident, window_seconds):
    """Record one attempt. The window starts at the first attempt."""
    key = _key(scope, ident)
    if cache.add(key, 1, window_seconds):
        return 1
    try:
        return cache.incr(key)
    except ValueError:          # expired between add() and incr()
        cache.add(key, 1, window_seconds)
        return 1


def throttle(scope, ident, limit, window_seconds):
    """Count an attempt and say whether it is allowed (True) or over the limit."""
    if too_many(scope, ident, limit):
        return False
    count(scope, ident, window_seconds)
    return True


def reset(scope, ident):
    cache.delete(_key(scope, ident))


# --- Headers ------------------------------------------------------------------
CSP = "; ".join([
    "default-src 'self'",
    # Inline scripts are used by the templates; external scripts are limited
    # to Acuity's scheduling embed.
    "script-src 'self' 'unsafe-inline' https://embed.acuityscheduling.com",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com",
    "img-src 'self' data:",
    "frame-src https://app.acuityscheduling.com https://*.acuityscheduling.com",
    "connect-src 'self'",
    # Forms post to us; checkout then redirects to Stripe's hosted page.
    "form-action 'self' https://checkout.stripe.com",
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "object-src 'none'",
])
PERMISSIONS = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()"


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        header = ("Content-Security-Policy-Report-Only"
                  if getattr(settings, "CSP_REPORT_ONLY", False) else "Content-Security-Policy")
        response.headers.setdefault(header, CSP)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        # Pages behind a login must not be kept by shared caches.
        if getattr(request, "user", None) is not None and request.user.is_authenticated:
            response.headers.setdefault("Cache-Control", "private, no-store")
        return response
