"""
cases/files.py — keeping client documents private.

Uploaded documents (green cards, passports, tax records...) are never served
as plain public files. Every link points to document_file(), which:

  1. requires a logged-in user,
  2. checks the document belongs to that user's own case (staff may open any),
  3. then hands the file over.

In production nginx does the actual sending: Django answers with an
"X-Accel-Redirect" header that points into an nginx location marked
`internal`, which the outside world cannot reach directly. Locally (and in
tests) Django streams the file itself. See docs/DEPLOY_STAGING.md.

Files are stored under random names (case_documents/<case id>/<random>.pdf),
so a file's address reveals nothing and can't be guessed.
"""

import mimetypes
import re

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_GET

# What clients may upload, recognised by the file's first bytes (not by the
# name or by what the browser claims).
SIGNATURES = (
    (b"%PDF-", ".pdf", "application/pdf"),
    (b"\x89PNG\r\n\x1a\n", ".png", "image/png"),
    (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
)
# Types a browser may show inline. Anything else is always downloaded.
INLINE_TYPES = {"application/pdf", "image/png", "image/jpeg"}


def sniff(upload):
    """Returns (extension, mime type) for a PDF/PNG/JPEG upload, else None.
    Leaves the file positioned at the start."""
    try:
        upload.seek(0)
        head = upload.read(16)
        upload.seek(0)
    except Exception:
        return None
    for magic, ext, mime in SIGNATURES:
        if head.startswith(magic):
            return ext, mime
    return None


def _safe_name(name):
    """A download name with no quotes, slashes or control characters."""
    name = re.sub(r'[^\w.\- ()]+', "_", name or "document").strip() or "document"
    return name[:120]


def can_open(user, document):
    return user.is_authenticated and (user.is_staff or document.case.client_id == user.id)


@login_required
@require_GET
def document_file(request, doc_id):
    from cases.models import Document
    document = get_object_or_404(Document.objects.select_related("case"), id=doc_id)
    if not can_open(request.user, document):
        raise Http404   # don't reveal that the file exists
    if not document.file:
        raise Http404

    mime = document.content_type if document.content_type in INLINE_TYPES else (
        mimetypes.guess_type(document.file.name)[0] or "application/octet-stream")
    disposition = "inline" if mime in INLINE_TYPES and request.GET.get("download") != "1" else "attachment"
    filename = _safe_name(document.original_filename)

    if getattr(settings, "PROTECTED_MEDIA_X_ACCEL", False):
        response = HttpResponse(content_type=mime)
        response["X-Accel-Redirect"] = settings.PROTECTED_MEDIA_INTERNAL_URL + document.file.name
    else:
        try:
            response = FileResponse(document.file.open("rb"), content_type=mime)
        except FileNotFoundError:
            raise Http404
    response["Content-Disposition"] = f'{disposition}; filename="{filename}"'
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    return response
