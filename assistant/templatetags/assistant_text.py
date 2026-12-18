"""Shows an assistant answer safely: everything escaped, then **bold**
turned into bold text and line breaks kept."""

import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def assistant_text(value):
    html = escape(value or "")
    html = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", html)
    html = html.replace("**", "")
    return mark_safe(html.replace("\n", "<br>"))
