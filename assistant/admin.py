from django.contrib import admin

from .models import Exchange


@admin.register(Exchange)
class ExchangeAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "by_staff", "question", "answered", "is_good")
    list_filter = ("by_staff", "answered", "is_good")
    search_fields = ("question", "answer")
    readonly_fields = ("user", "case", "by_staff", "question", "answer", "answered", "created_at")
