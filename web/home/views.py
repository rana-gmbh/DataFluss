from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse

from katalog.views import listed

from . import github


def _day(text):
    """The release's day from GitHub's ISO date, for the page's own date format (30. November 2026)."""
    from datetime import date

    try:
        return date.fromisoformat(str(text or "")[:10])
    except ValueError:
        return None


def index(request):
    templates = list(listed().order_by("-official", "-rating", "-downloads")[:3])
    for t in templates:  # pages of the template site, whose URLs this host does not have
        t.page_url = settings.SITE_URL + reverse("template_detail", args=[t.key], urlconf="datafluss_web.urls")
    return render(request, "home/index.html", {
        "release": {**(release := github.latest() or {}), "day": _day(release.get("date"))}, "releases": github.RELEASES, "repository": f"https://github.com/{github.REPOSITORY}",
        "templates": templates, "catalog_url": settings.SITE_URL, "sites_url": settings.SITES_URL, "home_url": settings.HOME_URL,
    })


def robots(request):
    return HttpResponse(f"User-agent: *\nDisallow: /sprache/\nSitemap: {settings.HOME_URL}/sitemap.xml\n", content_type="text/plain; charset=utf-8")


def sitemap(request):
    """The product page is one page; the catalog and the websites have sitemaps of their own."""
    return HttpResponse(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                        f"<url><loc>{settings.HOME_URL}/</loc></url></urlset>\n", content_type="application/xml")


def not_found(request, exception=None):
    return render(request, "home/404.html", {"catalog_url": settings.SITE_URL}, status=404)
