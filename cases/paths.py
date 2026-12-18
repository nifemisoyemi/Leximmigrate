"""Where uploaded documents are stored. Kept free of other imports because
cases/models.py and its migrations use it."""

import os
import uuid


def document_upload_path(instance, filename):
    """Random, unguessable storage name. The client's own file name is kept
    only in Document.original_filename, for display."""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext not in {".pdf", ".png", ".jpg", ".jpeg", ".zip"}:
        ext = ""
    return f"case_documents/{instance.case_id or 0}/{uuid.uuid4().hex}{ext}"
