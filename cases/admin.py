from django.contrib import admin
from django.utils.html import format_html

from . import services
from .models import (
    Lead, Case, CaseStep, Document, Consultation,
    InternalNote, Message, StatusUpdate, ProceduralEvent, Payment,
)


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    """Write a message to a client. It appears in their portal under Messages,
    and they get an email saying a message is waiting."""
    list_display = ("subject", "case", "kind", "created_at", "was_read")
    list_filter = ("kind",)
    search_fields = ("subject", "body", "case__client__email")
    fields = ("case", "subject", "body")
    autocomplete_fields = ()

    @admin.display(boolean=True, description="Read by client")
    def was_read(self, obj):
        return obj.read_at is not None

    def get_readonly_fields(self, request, obj=None):
        # A sent message is a record: it can be read here but not rewritten.
        return ("case", "subject", "body") if obj else ()

    def save_model(self, request, obj, form, change):
        if not change:
            obj.kind = Message.Kind.ATTORNEY
            obj.sender = request.user
        super().save_model(request, obj, form, change)
        if not change:
            from cases.notifications import send_attorney_message
            send_attorney_message(obj)
            self.message_user(request, "Message sent. The client has been emailed that it is waiting.")


@admin.register(Lead)
class LeadAdmin(admin.ModelAdmin):
    list_display = ("first_name", "last_name", "email", "status", "likely_eligible", "created_at")
    list_filter = ("status", "likely_eligible")
    search_fields = ("first_name", "last_name", "email")


@admin.register(Case)
class CaseAdmin(admin.ModelAdmin):
    list_display = ("id", "client", "application_type", "package", "chosen_options", "status",
                    "documents_submitted_at", "current_step", "last_activity_at")

    @admin.display(description="Chosen (e.g. agencies)")
    def chosen_options(self, obj):
        return ", ".join(o.code for o in obj.options.all()) or "—"

    list_filter = ("status", "application_type")
    search_fields = ("client__username", "client__email")
    actions = ["approve_document_review", "return_to_client", "complete_firm_step"]
    filter_horizontal = ("applicable_categories",)

    @admin.action(description="Approve document review (opens the filing step)")
    def approve_document_review(self, request, queryset):
        for case in queryset:
            services.pass_review(case, reviewer=request.user)
        self.message_user(request, f"Review approved for {queryset.count()} case(s).")

    @admin.action(description="Return to client for changes (mark documents 'needs revision' first)")
    def return_to_client(self, request, queryset):
        for case in queryset:
            services.return_for_changes(case)
        self.message_user(request, f"Returned {queryset.count()} case(s). Each client has "
                                   "been told their checklist is open again.")

    @admin.action(description="Mark our current step as done (e.g. request filed) and notify the client")
    def complete_firm_step(self, request, queryset):
        done = 0
        for case in queryset:
            if services.complete_firm_step(case):
                done += 1
        skipped = queryset.count() - done
        message = f"Completed our step on {done} case(s)."
        if skipped:
            message += (f" {skipped} had no firm-performed step open right now "
                        "(check that the documents were approved first).")
        self.message_user(request, message)


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    """The review queue. Filter status = 'Under review' for today's work."""
    list_display = ("id", "case", "category", "original_filename", "file_link",
                    "status", "uploaded_at", "reviewed_by")
    list_filter = ("status", "category")
    search_fields = ("case__client__email", "original_filename")
    readonly_fields = ("case", "category", "file", "original_filename",
                       "content_type", "size_bytes", "uploaded_at")
    fields = ("case", "category", "file", "original_filename", "status",
              "review_note", "reviewed_by", "reviewed_at")
    actions = ["approve_selected", "needs_revision_selected"]

    # --- Staff uploading a file FOR a client (e.g. the records we obtained) ---
    # "Add document" is only for categories marked "firm provided". Client
    # uploads still come only from the portal.
    add_fields = ("case", "category", "file")

    def get_fields(self, request, obj=None):
        return self.add_fields if obj is None else self.fields

    def get_readonly_fields(self, request, obj=None):
        return () if obj is None else self.readonly_fields

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name == "category" and request.resolver_match.url_name.endswith("_add"):
            from catalog.models import DocumentCategory
            kwargs["queryset"] = DocumentCategory.objects.filter(is_firm_provided=True)
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        is_new = not change
        if is_new:
            from django.utils import timezone
            obj.original_filename = obj.file.name.rsplit("/", 1)[-1]
            obj.size_bytes = obj.file.size
            from cases.files import sniff
            found = sniff(obj.file)
            obj.content_type = found[1] if found else ""
            obj.status = Document.Status.APPROVED
            obj.reviewed_by = request.user
            obj.reviewed_at = timezone.now()
        # Editing one document and setting it to "Needs revision" (or changing
        # the note on one that already is) tells the client, the same as the
        # "Mark selected 'needs revision'" action on the list page does.
        notify_revision = bool(
            change and obj.status == Document.Status.NEEDS_REVISION
            and ("status" in form.changed_data or "review_note" in form.changed_data)
        )
        if notify_revision:
            from django.utils import timezone
            obj.reviewed_by = obj.reviewed_by or request.user
            obj.reviewed_at = timezone.now()
        super().save_model(request, obj, form, change)
        if notify_revision:
            self._changes_needed(obj.case)
            self.message_user(request, "The client has been told which documents need "
                                       "changes. They get one email, however many "
                                       "documents you mark.")
        if is_new and obj.category.is_firm_provided:
            from cases.notifications import send_records_ready
            send_records_ready(obj)
            self.message_user(request, "File added. The client has been emailed that it is ready.")

    @admin.display(description="File")
    def file_link(self, obj):
        if obj.file:
            return format_html('<a href="{}" target="_blank" rel="noopener">open</a>', obj.download_url)
        return "—"

    @admin.action(description="Approve selected documents")
    def approve_selected(self, request, queryset):
        from django.utils import timezone
        queryset.update(status=Document.Status.APPROVED,
                        reviewed_by=request.user, reviewed_at=timezone.now())

    @admin.action(description="Mark selected 'needs revision' (add notes on each doc first)")
    def needs_revision_selected(self, request, queryset):
        from django.utils import timezone
        queryset.update(status=Document.Status.NEEDS_REVISION,
                        reviewed_by=request.user, reviewed_at=timezone.now())
        for case in {doc.case for doc in queryset.select_related("case")}:
            self._changes_needed(case)
        self.message_user(request, f"{queryset.count()} document(s) marked. Each client "
                                   "gets one email listing what to fix.")

    @staticmethod
    def _changes_needed(case):
        """A document needs changes: reopen the client's checklist if it was
        with the attorney, and tell the client once."""
        from cases import services
        from cases.models import Case
        from cases.notifications import notify_changes_needed
        if case.status == Case.Status.PENDING_REVIEW:
            services.return_for_changes(case)      # sends the notice itself
        else:
            notify_changes_needed(case)

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ("id", "user", "package", "status", "amount_cents", "created_at")
    list_filter = ("status",)


admin.site.register([CaseStep, Consultation, InternalNote, StatusUpdate, ProceduralEvent])