"""The numbers of the civics test, in one place.

Source: USCIS, "128 Civics Questions and Answers (2025 version)", form M-1778
(09/25), first page. Checked against that document on December 5, 2026."""

EDITION = "2025"

# Standard test: the officer asks up to 20 questions; 12 right passes.
ASKED = 20
PASS_MARK = 12

# 65/20 version (65 or older, permanent resident 20+ years): 10 questions
# from the starred list; 6 right passes.
ASKED_SHORT = 10
PASS_MARK_SHORT = 6
