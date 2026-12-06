"""Turns a step's text into clean HTML.

Step text is written by staff (in the seed files or the admin) as plain
paragraphs, with "1. " lines for numbered lists and "- " lines for bullets.
It may contain trusted HTML such as <strong>. This filter makes real lists
out of those lines, so the page can style them properly."""

import re

from django import template
from django.utils.safestring import mark_safe

register = template.Library()

_NUMBERED = re.compile(r"^\d+\.\s+")


def _kind(line):
    if _NUMBERED.match(line):
        return "ol"
    if line.startswith("- "):
        return "ul"
    return "p"


@register.filter
def step_html(text):
    out = []
    for block in re.split(r"\n\s*\n", (text or "").strip()):
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        # Group neighbouring lines of the same kind: a heading line followed
        # by "- " lines becomes a paragraph and then a list.
        runs = []
        for line in lines:
            kind = _kind(line)
            if runs and runs[-1][0] == kind:
                runs[-1][1].append(line)
            else:
                runs.append((kind, [line]))
        for kind, group in runs:
            if kind == "ol":
                out.append("<ol>" + "".join(f"<li>{_NUMBERED.sub('', l)}</li>" for l in group) + "</ol>")
            elif kind == "ul":
                out.append("<ul>" + "".join(f"<li>{l[2:]}</li>" for l in group) + "</ul>")
            else:
                out.append("<p>" + "<br>".join(group) + "</p>")
    return mark_safe("".join(out))
