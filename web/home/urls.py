"""The URLs of datafluss.de (home/middleware.py switches to them by host)."""
from django.urls import path
from katalog import views as katalog_views
from konten import views as konten_views

from . import views

# Legal pages live once, on the template site (one text for all three hosts); the main page links there.
urlpatterns = [
    path("", views.index, name="home"),
    path("en/", views.index, {"language": "en"}, name="home_en"),  # the English page at an address of its own
    path("service/", views.services, name="services"),  # what Rana GmbH offers around DataFluss, with a contact form
    path("en/service/", views.services, {"language": "en"}, name="services_en"),
    path("sprache/<str:code>/", konten_views.language, name="language"),
    path("healthz/", katalog_views.healthz, name="healthz"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="home_sitemap"),
]

handler404 = "home.views.not_found"  # the catalog's 404 page needs the catalog's URLs
