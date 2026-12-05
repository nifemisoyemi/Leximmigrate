from django.urls import path

from . import views

app_name = "quiz"

urlpatterns = [
    path("", views.start, name="start"),
    path("begin/", views.begin, name="begin"),
    path("question/", views.question, name="question"),
    path("back/", views.back, name="back"),
    path("change-answer/", views.change_answer, name="change_answer"),
    path("contact/", views.contact, name="contact"),
    path("followup/", views.followup, name="followup"),
    path("result/", views.result, name="result"),
    # Per-application pages. These MUST stay last: "<slug>/" would otherwise
    # swallow the fixed paths above (question/, back/, ...).
    path("<slug:slug>/", views.intro, name="intro"),
    path("<slug:slug>/begin/", views.begin, name="begin_app"),
]