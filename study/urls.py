from django.urls import path

from . import views

app_name = "study"

urlpatterns = [
    path("", views.home, name="home"),
    path("cards/", views.cards, name="cards"),
    path("english/", views.english, name="english"),
    path("cards/mark/", views.mark, name="mark"),
    path("test/start/", views.test_start, name="test_start"),
    path("test/<int:test_id>/", views.test, name="test"),
    path("test/<int:test_id>/result/", views.result, name="result"),
]
