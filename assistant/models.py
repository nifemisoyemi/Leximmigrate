from django.conf import settings
from django.db import models


class Exchange(models.Model):
    """One question and the assistant's answer. Every exchange is kept so the
    firm can read what the assistant told people and mark answers good or bad."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE,
                             related_name="assistant_exchanges")
    # The case the question was asked about (its service, package and steps
    # were given to the assistant as background).
    case = models.ForeignKey("cases.Case", null=True, blank=True, on_delete=models.SET_NULL,
                             related_name="assistant_exchanges")
    # True when a staff member asked from the staff test page, not a client.
    by_staff = models.BooleanField(default=False)
    question = models.TextField()
    answer = models.TextField()
    # False when the assistant could not be reached and a fallback was shown.
    answered = models.BooleanField(default=True)
    # Staff review: None = not reviewed yet.
    is_good = models.BooleanField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.question[:60]}"
