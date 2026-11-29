"""Wikipedia in own tables (tables/wikipedia.py): search and import from a table's list, and on a record page an
update from Wikipedia or, for a record that came from nowhere, taking an article over into it."""
from django.contrib import messages
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core import audit

from . import wikipedia
from .models import Record
from .views_records import _record, _table


def _wiki_table(request, key):
    table = _table(request, key, edit=True)
    if not wikipedia.supports(table):
        raise Http404
    return table


def _language(value):
    return value if value in wikipedia.LANGUAGES else wikipedia.default_language()


@require_GET
def wikipedia_search(request, key):
    table = _wiki_table(request, key)
    query = request.GET.get("q", "").strip()
    lang = _language(request.GET.get("sprache"))
    context = {"table": table, "q": query, "results": [], "problem": ""}
    if query:
        try:
            results = wikipedia.search(query, lang)
        except wikipedia.WikipediaError as exc:
            context["problem"] = str(exc)
        else:
            id_key = (wikipedia.config_of(table).get("fields") or {}).get("wikipedia_id")
            refs = [wikipedia.wiki_ref(lang, r["id"]) for r in results]
            known = {}
            if id_key:
                for record in Record.objects.filter(table=table, **{f"values__{id_key}__in": refs}):
                    known[record.values.get(id_key)] = reverse("record_detail", args=[table.key, record.pk])
            thumb = reverse("wikipedia_thumb", args=[table.key])
            for result in results:
                result["lang"] = lang
                result["record_url"] = known.get(wikipedia.wiki_ref(lang, result["id"]), "")
                result["thumb_url"] = f"{thumb}?{_query(result['thumb'])}" if result["thumb"] else ""
            context["results"] = results
    return render(request, "tables/_wiki_results.html", context)


def _query(url):
    from urllib.parse import urlencode

    return urlencode({"u": url})


@require_GET
def wikipedia_thumb(request, key):
    """A small picture for the search, fetched by the server: the page itself never talks to Wikipedia."""
    _wiki_table(request, key)
    url = request.GET.get("u", "")
    if not wikipedia.image_url_allowed(url):
        raise Http404
    try:
        body, extension = wikipedia.fetch_image(url, limit=2 * 1024 * 1024)
    except wikipedia.WikipediaError:
        raise Http404
    response = HttpResponse(body, content_type="image/jpeg" if extension == "jpg" else "image/png")
    response["Cache-Control"] = "private, max-age=86400"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def _wanted(request):
    lang = request.POST.get("lang")
    try:
        pageid = int(request.POST.get("id", ""))
    except ValueError:
        pageid = 0
    if lang not in wikipedia.LANGUAGES or pageid <= 0:
        raise Http404
    return lang, pageid


def _report(request, problems):
    if problems:
        messages.warning(request, _("Nicht alles kam von Wikipedia an: %(problems)s") % {"problems": " ".join(problems[:3])})


@require_POST
def wikipedia_import(request, key):
    table = _wiki_table(request, key)
    lang, pageid = _wanted(request)
    try:
        record, created, problems = wikipedia.create(table, lang, pageid, request.user)
    except wikipedia.WikipediaError as exc:
        messages.error(request, str(exc))
        return redirect("table_records", key=table.key)
    if created:
        audit.log("table", f"Aus Wikipedia übernommen: {record.title} ({wikipedia.wiki_ref(lang, pageid)})", request=request, target=record.pk)
        messages.success(request, _("%(title)s wurde aus der Wikipedia übernommen.") % {"title": record.title})
    else:
        messages.info(request, _("%(title)s ist schon im Wiki.") % {"title": record.title})
    _report(request, problems)
    return redirect("record_detail", key=table.key, pk=record.pk)


@require_POST
def wikipedia_refresh(request, key, pk):
    """Update a record from Wikipedia: by its article, or with the article chosen in the search (lang and id posted)."""
    table = _wiki_table(request, key)
    record = _record(table, pk)
    if request.POST.get("id"):
        lang, pageid = _wanted(request)
        other = wikipedia.find_record(table, lang, pageid)
        if other is not None and other.pk != record.pk:
            messages.info(request, _("Dieser Artikel ist schon als %(title)s im Wiki.") % {"title": other.title})
            return redirect("record_detail", key=table.key, pk=other.pk)
    else:
        id_key = (wikipedia.config_of(table).get("fields") or {}).get("wikipedia_id")
        found = wikipedia.parse_ref((record.values or {}).get(id_key or "", ""))
        if found is None:
            raise Http404
        lang, pageid = found
    try:
        problems = wikipedia.fill(record, wikipedia.article(lang, pageid=pageid), request.user)
    except wikipedia.WikipediaError as exc:
        messages.error(request, str(exc))
        return redirect("record_detail", key=table.key, pk=record.pk)
    audit.log("table", f"Mit Wikipedia abgeglichen: {record.title}", request=request, target=record.pk)
    messages.success(request, _("%(title)s wurde mit der Wikipedia abgeglichen.") % {"title": record.title})
    _report(request, problems)
    return redirect("record_detail", key=table.key, pk=record.pk)
