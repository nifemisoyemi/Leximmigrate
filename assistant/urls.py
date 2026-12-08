from django.urls import path

from . import views

app_name = "assistant"

urlpatterns = [
    path("portal/ask/", views.ask, name="ask"),
    path("staff/assistant/", views.staff_test, name="staff_test"),
]
