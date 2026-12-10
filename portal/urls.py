from django.urls import path

from . import account, views

app_name = "portal"

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("step/<int:step_id>/", views.step_detail, name="step"),
    path("s/<slug:key>/", views.section, name="section"),
    path("application/", views.application, name="application"),
    path("forms/", views.forms_library, name="forms"),
    path("my-forms/", views.my_forms, name="my_forms"),
    path("my-documents/", views.my_documents, name="my_documents"),
    path("messages/", views.messages_inbox, name="messages"),
    path("welcome-done/", views.welcome_done, name="welcome_done"),
    path("switch/<int:case_id>/", views.switch_case, name="switch_case"),
    path("finish/", views.finish, name="finish"),
    path("upgrade/", views.upgrade, name="upgrade"),
    path("upgrade/done/", views.upgrade_done, name="upgrade_done"),
    path("documents/", views.documents, name="documents"),
    path("packet/", views.packet, name="packet"),
    path("packet/download/", views.packet_zip, name="packet_zip"),
    path("packet/guide/", views.packet_guide_pdf, name="packet_guide"),
    path("appointments/", views.appointments, name="appointments"),
    path("resources/", views.resources, name="resources"),
    path("help/", views.help_center, name="help"),
    path("help/message/", views.help_message, name="help_message"),
    path("appointments/meetings/", views.meetings_block, name="meetings_block"),
    path("account/", account.account, name="account"),
    path("receipt/<int:payment_id>/", account.receipt, name="receipt"),
]