from django.conf import settings
from django.http import HttpResponse
from django.shortcuts import render
from django.template.response import TemplateResponse
from django.utils import translation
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


def index(request, language=None):
    """The main page: at / in the visitor's language (the switch, else the browser), at /en/ always in English,
    so search engines find both (hreflang in the page and the sitemap)."""
    if language:
        with translation.override(language):
            response = _index(request)
            response.render()
        response["Content-Language"] = language
        return response
    return _index(request)


def _index(request):
    templates = list(listed().order_by("-official", "-rating", "-downloads")[:3])
    for t in templates:  # pages of the template site, whose URLs this host does not have
        t.page_url = settings.SITE_URL + reverse("template_detail", args=[t.key], urlconf="datafluss_web.urls")
    return TemplateResponse(request, "home/index.html", {
        "release": {**(release := github.latest() or {}), "day": _day(release.get("date"))}, "releases": github.RELEASES, "repository": f"https://github.com/{github.REPOSITORY}",
        "templates": templates, "catalog_url": settings.SITE_URL, "sites_url": settings.SITES_URL, "home_url": settings.HOME_URL,
    })


def robots(request):
    return HttpResponse(f"User-agent: *\nDisallow: /sprache/\nSitemap: {settings.HOME_URL}/sitemap.xml\n", content_type="text/plain; charset=utf-8")


def sitemap(request):
    """The product page is one page; the catalog and the websites have sitemaps of their own."""
    home = settings.HOME_URL
    pages = {"de": f"{home}/", "en": f"{home}/en/"}
    alternates = "".join(f'<xhtml:link rel="alternate" hreflang="{code}" href="{url}"/>' for code, url in pages.items())
    alternates += f'<xhtml:link rel="alternate" hreflang="x-default" href="{pages["de"]}"/>'
    urls = "".join(f"<url><loc>{url}</loc>{alternates}</url>" for url in pages.values())
    return HttpResponse(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                        f'xmlns:xhtml="http://www.w3.org/1999/xhtml">{urls}</urlset>\n', content_type="application/xml")


def not_found(request, exception=None):
    return render(request, "home/404.html", {"catalog_url": settings.SITE_URL}, status=404)
