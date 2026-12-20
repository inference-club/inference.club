from django.urls import path

from . import views

urlpatterns = [
    # Public build/version metadata (frontend version indicator).
    path("meta/", views.meta, name="meta"),
    # Public changelog of the running build (?limit=, ?type=).
    path("meta/changelog/", views.changelog, name="meta-changelog"),
]
