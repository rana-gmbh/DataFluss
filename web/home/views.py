from django.conf import settings
from django.core.mail import EmailMessage
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.template.response import TemplateResponse
from django.utils import translation
from django.utils.translation import gettext as _, gettext_noop
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from katalog.views import listed
from konten import limits

from . import github

APP_STORE = "https://apps.apple.com/app/id6846779672"  # DataFluss for iPhone and iPad; the store picks the visitor's country


def _day(text):
    """The release's day from GitHub's ISO date, for the page's own date format (30. November 2026)."""
    from datetime import date

    try:
        return date.fromisoformat(str(text or "")[:10])
    except ValueError:
        return None


def _in_language(language, make):
    """A page at an address of its own language (/en/…): rendered in that language whatever the visitor chose,
    so search engines find both (hreflang in the page and the sitemap)."""
    if language:
        with translation.override(language):
            response = make()
            if hasattr(response, "render"):
                response.render()
        response["Content-Language"] = language
        return response
    return make()


def _common(page):
    """What every page of the main page shares: the header's links and the page's own addresses in both languages."""
    english = translation.get_language() == "en"
    return {
        "releases": github.RELEASES, "repository": f"https://github.com/{github.REPOSITORY}",
        "catalog_url": settings.SITE_URL, "sites_url": settings.SITES_URL, "home_url": settings.HOME_URL,
        "root": "/en/" if english else "/", "page_de": f"/{page}", "page_en": f"/en/{page}",
        "page_url": settings.HOME_URL + (f"/en/{page}" if english else f"/{page}"),
        "services_url": reverse("services_en" if english else "services"), "app_store": APP_STORE,
    }


def index(request, language=None):
    """The main page: at / in the visitor's language (the switch, else the browser), at /en/ always in English."""
    return _in_language(language, lambda: _index(request))


def _index(request):
    templates = list(listed().order_by("-official", "-rating", "-downloads")[:3])
    for t in templates:  # pages of the template site, whose URLs this host does not have
        t.page_url = settings.SITE_URL + reverse("template_detail", args=[t.key], urlconf="datafluss_web.urls")
    return TemplateResponse(request, "home/index.html", {
        **_common(""), "release": {**(release := github.latest() or {}), "day": _day(release.get("date"))}, "templates": templates,
    })


# ---------------------------------------------------------------- the services of Rana GmbH

TOPICS = [  # what an enquiry is about; the key goes into the mail's subject
    ("database", gettext_noop("Eine Datenbank erstellen oder anpassen")),
    ("replace", gettext_noop("Ein altes oder teures System ablösen")),
    ("hosting", gettext_noop("Hosting und Wartung")),
    ("other", gettext_noop("Etwas anderes")),
]
MESSAGE_MIN = 20


def _enquiry(request):
    """The form's fields, cleaned: whitespace folded, lengths held, the topic one of ours."""
    def text(name, size):
        return " ".join(request.POST.get(name, "").split())[:size]
    topic = request.POST.get("topic", "")
    return {"name": text("name", 120), "organisation": text("organisation", 160), "email": text("email", 200),
            "phone": text("phone", 60), "topic": topic if topic in dict(TOPICS) else "", "message": request.POST.get("message", "").strip()[:4000]}


def _errors(form):
    found = []
    if not form["name"]:
        found.append(_("Bitte Ihren Namen angeben."))
    try:
        validate_email(form["email"])
    except ValidationError:
        found.append(_("Bitte eine gültige E-Mail-Adresse angeben, damit wir antworten können."))
    if not form["topic"]:
        found.append(_("Bitte wählen, worum es geht."))
    if len(form["message"]) < MESSAGE_MIN:
        found.append(_("Bitte beschreiben Sie Ihr Anliegen in ein paar Sätzen."))
    return found


def _send_enquiry(form):
    """The enquiry goes to Rana GmbH as one mail; answering it answers the sender (Reply-To)."""
    lines = [f"{label}: {form[key]}" for key, label in (("name", "Name"), ("organisation", "Firma / Organisation"), ("email", "E-Mail"), ("phone", "Telefon"))
             if form[key]]
    body = "Anfrage über datafluss.de/service\n\n" + "\n".join(lines) + f"\nThema: {dict(TOPICS)[form['topic']]}\n\n{form['message']}\n"
    EmailMessage(f"Anfrage über datafluss.de: {dict(TOPICS)[form['topic']]}", body, None, settings.SERVICE_NOTIFY, reply_to=[form["email"]]).send()


@csrf_exempt  # no session and no cookie on this host; the form carries a signed stamp and a trap field instead (konten/limits.py)
def services(request, language=None):
    """What Rana GmbH offers around DataFluss, with a form that sends an enquiry by mail."""
    return _in_language(language, lambda: _services(request, language))


def _services(request, language):
    page = reverse("services_en" if language == "en" else "services")
    form, errors, sent = {"topic": ""}, [], request.GET.get("gesendet") == "1"
    if request.method == "POST":
        form = _enquiry(request)
        if not limits.looks_human(request):
            return redirect(page)  # a bot, or the form was open for a moment only: nothing is sent, nothing said
        errors = _errors(form)
        if not errors and not limits.allowed("contact", limits.client_ip(request)):
            errors = [_("Von dieser Adresse kamen heute schon viele Anfragen. Bitte schreiben Sie uns direkt per E-Mail.")]
        if not errors:
            _send_enquiry(form)
            return redirect(f"{page}?gesendet=1#kontakt")
    return render(request, "home/services.html", {
        **_common("service/"), "topics": TOPICS, "form": form, "errors": errors, "sent": sent, "services_page": True, "form_action": page,
        "stamp": limits.form_stamp(), "contact_mail": settings.SERVICE_NOTIFY[0] if settings.SERVICE_NOTIFY else "",
    }, status=400 if errors else 200)


def robots(request):
    return HttpResponse(f"User-agent: *\nDisallow: /sprache/\nSitemap: {settings.HOME_URL}/sitemap.xml\n", content_type="text/plain; charset=utf-8")


def sitemap(request):
    """The main page and the service page in both languages; the catalog and the websites have sitemaps of their own."""
    home = settings.HOME_URL
    urls = ""
    for page in ("", "service/"):
        pages = {"de": f"{home}/{page}", "en": f"{home}/en/{page}"}
        alternates = "".join(f'<xhtml:link rel="alternate" hreflang="{code}" href="{url}"/>' for code, url in pages.items())
        alternates += f'<xhtml:link rel="alternate" hreflang="x-default" href="{pages["de"]}"/>'
        urls += "".join(f"<url><loc>{url}</loc>{alternates}</url>" for url in pages.values())
    return HttpResponse(f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                        f'xmlns:xhtml="http://www.w3.org/1999/xhtml">{urls}</urlset>\n', content_type="application/xml")


def not_found(request, exception=None):
    return render(request, "home/404.html", {"catalog_url": settings.SITE_URL}, status=404)
