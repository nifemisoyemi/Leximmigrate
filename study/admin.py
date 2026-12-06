from django.contrib import admin

from .models import CardProgress, CivicsQuestion, PracticeTest


@admin.register(CivicsQuestion)
class CivicsQuestionAdmin(admin.ModelAdmin):
    """Edit an answer here when an office changes hands (a new Speaker, a new
    Chief Justice...). USCIS lists the current answers on its
    "Check for Test Updates" page."""
    list_display = ("number", "text", "section", "is_65_20", "answer_changes")
    list_filter = ("edition", "section", "is_65_20", "answer_changes")
    search_fields = ("text", "answers")


@admin.register(PracticeTest)
class PracticeTestAdmin(admin.ModelAdmin):
    list_display = ("user", "started_at", "finished_at", "score", "total", "pass_mark")
    readonly_fields = ("user", "question_ids", "results", "pass_mark", "short_version",
                       "started_at", "finished_at")


admin.site.register(CardProgress)
