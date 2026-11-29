"""The template "Persönliches Wiki": formatted text (tables/markdown.py) and the Wikipedia import (tables/wikipedia.py),
against a local stand-in for Wikipedia, never the real one."""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase
from django.urls import reverse
from PIL import Image

from core.context_user import set_current_user
from core.models import Role, SchoolSettings
from tables import blueprints, markdown, services, template_check, wikipedia
from tables.models import Attachment, Field, Record, Table

from .base import AppTestCase

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wikipedia"
TEMPLATE = blueprints._read(blueprints.LIBRARY / "wiki.json")


def jpeg(size=(40, 30), color=(30, 120, 200)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


class FakeWikipedia(BaseHTTPRequestHandler):
    """Answers like the Action API of de.wikipedia.org and upload.wikimedia.org; `base` is its own address."""

    base = ""
    calls = []
    missing = False

    def log_message(self, *args):
        pass

    def answer(self, status, body, kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        FakeWikipedia.calls.append((parts.path, query, dict(self.headers)))
        if parts.path.startswith("/img/"):
            return self.answer(200, jpeg((2400, 1600)) if "big" in parts.path else jpeg(), "image/jpeg")
        if parts.path != "/de/w/api.php":
            return self.answer(404, b"")
        if query.get("action") == "parse":
            if FakeWikipedia.missing:
                return self.answer(200, {"error": {"code": "nosuchpageid", "info": "There is no page with ID 4711."}})
            text = (FIXTURES / "berlin.html").read_text(encoding="utf-8")
            return self.answer(200, {"parse": {"title": "Berlin", "pageid": 4711, "revid": 1, "text": text, "displaytitle": "Berlin"}})
        if query.get("generator") == "search":
            return self.answer(200, {"query": {"pages": [
                {"pageid": 99, "title": "Berlin-Mitte", "index": 2, "description": "Ortsteil"},
                {"pageid": 4711, "title": "Berlin", "index": 1, "description": "Hauptstadt <b>Deutschlands</b>",
                 "thumbnail": {"source": f"{FakeWikipedia.base}/img/thumb.jpg"}},
            ]}})
        if query.get("pageids"):
            return self.answer(200, {"query": {"pages": [{"pageid": 4711, "title": "Berlin", "pageimage": "Berliner_Fernsehturm_2019.jpg",
                                                          "description": "Hauptstadt Deutschlands", "fullurl": "https://de.wikipedia.org/wiki/Berlin"}]}})
        if query.get("prop") == "imageinfo":
            pages = []
            for title in query["titles"].split("|"):
                name = title.split(":", 1)[1]
                pages.append({"title": f"Datei:{name}", "imageinfo": [{
                    "thumburl": f"{FakeWikipedia.base}/img/{'big' if 'Fernsehturm' in name else 'small'}-{name.replace(' ', '_')}",
                    "url": f"{FakeWikipedia.base}/img/orig.jpg", "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{name.replace(' ', '_')}",
                    "mime": "image/jpeg",
                    "extmetadata": {"Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:Ada">Ada Fotografin</a>'},
                                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                                    "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"}}}]})
            return self.answer(200, {"query": {"pages": pages}})
        return self.answer(200, {"error": {"code": "badquery"}})


class StandIn:
    """Starts the stand-in and points tables/wikipedia.py at it."""

    def setUp(self):
        super().setUp()
        FakeWikipedia.calls, FakeWikipedia.missing = [], False
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeWikipedia)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        host = f"127.0.0.1:{self.server.server_port}"
        FakeWikipedia.base = f"http://{host}"
        for name, value in (("API", f"http://{host}/{{lang}}/w/api.php"), ("IMAGE_HOSTS", (host,))):
            patcher = mock.patch.object(wikipedia, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class WikiTemplateMixin:
    def apply(self):
        SchoolSettings.load()
        SchoolSettings.objects.filter(pk=1).update(modules_off=["schulverwaltung"])
        set_current_user(self.it)
        blueprints.apply(TEMPLATE, self.it, demo=True)
        self.wiki = Table.objects.get(key="wiki_artikel")

    def article(self, title, text="", **values):
        return services.create_record(self.wiki, {"f_titel": title, "f_text": text, **values})


# ---------------------------------------------------------------- formatted text

class MarkdownTests(SimpleTestCase):
    def test_formats(self):
        html = markdown.render("# Titel\n**fett** *kursiv* ++unter++ ~~weg~~ `x<y`\nzweite Zeile\n\n- a\n  - b\n1. c\n\n> zitiert\n\n---")
        for part in ("<h2>Titel</h2>", "<strong>fett</strong>", "<em>kursiv</em>", "<u>unter</u>", "<s>weg</s>", "<code>x&lt;y</code>",
                     "<br>", "<ul><li>a<ul><li>b</li></ul>", "<ol><li>c</li></ol>", "<blockquote><p>zitiert</p></blockquote>", "<hr>"):
            self.assertIn(part, html)

    def test_nothing_of_its_own_gets_through(self):
        html = markdown.render('<script>alert(1)</script> <img src=x onerror=alert(1)> [x](javascript:alert(1)) [y](https://ok.example/"onmouseover=)\n'
                               '[[A"><script>|b]] \\*kein\\*')
        self.assertNotIn("<script", html)
        self.assertNotIn("<img", html)
        self.assertNotIn('href="javascript', html)
        self.assertNotIn('"onmouseover', html.replace("&quot;onmouseover", ""))
        self.assertIn("*kein*", html)

    def test_links(self):
        html = markdown.render("[Seite](https://example.org/a_b) und https://example.org/c. und mailto:x", wiki=None)
        self.assertIn('<a href="https://example.org/a_b" rel="noopener nofollow" target="_blank">Seite</a>', html)
        self.assertIn('href="https://example.org/c"', html)

    def test_wiki_links_ask_where_they_lead(self):
        places = {"Berlin": {"href": "/tabellen/wiki/1/", "kind": "local"}, "Paris": {"href": "https://de.wikipedia.org/wiki/Paris", "kind": "external"}}
        html = markdown.render("[[Berlin]], [[Paris|die Stadt]] und [[Nirgendwo]]", wiki=places.get)
        self.assertIn('<a href="/tabellen/wiki/1/" class="md-wiki-local">Berlin</a>', html)
        self.assertIn('class="md-wiki-external" rel="noopener nofollow" target="_blank">die Stadt</a>', html)
        self.assertIn('<span class="md-wiki-missing" title="Nirgendwo">Nirgendwo</span>', html)
        self.assertEqual(markdown.wiki_titles("[[A]] [[B|x]] [[A]] [[New_York]]"), ["A", "B", "New York"])


class ConverterTests(SimpleTestCase):
    def test_an_article_as_markdown(self):
        text, files = wikipedia.to_markdown((FIXTURES / "berlin.html").read_text(encoding="utf-8"))
        self.assertTrue(text.startswith("**Berlin** ist die [[Hauptstadt]] der [[Deutschland|Bundesrepublik Deutschland]]"))
        self.assertIn("# Geschichte", text)
        self.assertIn("[offizieller Seite](https://www.berlin.de/)", text)
        self.assertIn("- Eins mit [[Spree]]\n  - Unterpunkt\n- Zwei", text)
        self.assertIn("> Ich bin ein Berliner.", text)
        self.assertIn(r"2\*3 = 6_x und \[eckig\]", text)  # what would format is escaped
        for gone in ("alert", "[1]", "Einzelnachweise", "Leere Sektion", "Navi", "Bearbeiten", "Einwohner 3", "Begriffsklärung", "Kategorie]]", "Gibtsnicht]]"):
            self.assertNotIn(gone, text)
        self.assertEqual(files, ["Datei:Berliner Fernsehturm 2019.jpg", "Datei:Brandenburger Tor abends.jpg"])  # no icons

    def test_the_markdown_shows_what_the_article_says(self):
        text, _files = wikipedia.to_markdown((FIXTURES / "berlin.html").read_text(encoding="utf-8"))
        html = markdown.render(text)
        self.assertIn("2*3 = 6_x und [eckig]", html)
        self.assertIn("<li>1990 war ein Jahr</li>", html)

    def test_only_pictures_at_wikimedia_and_no_svg(self):
        self.assertTrue(wikipedia.image_url_allowed("https://upload.wikimedia.org/wikipedia/commons/thumb/a/a1/X.svg/800px-X.svg.png"))
        self.assertFalse(wikipedia.image_url_allowed("https://upload.wikimedia.org/wikipedia/commons/a/a1/X.svg"))
        self.assertFalse(wikipedia.image_url_allowed("https://evil.example/x.jpg"))
        self.assertFalse(wikipedia.image_url_allowed("file:///etc/passwd"))

    def test_pictures_are_scaled_down_and_stripped(self):
        body, extension = wikipedia.reencode(jpeg((3000, 1000)))
        self.assertEqual(extension, "jpg")
        with Image.open(io.BytesIO(body)) as image:
            self.assertEqual(image.size, (wikipedia.MAX_SIDE, 533))
        with self.assertRaises(wikipedia.WikipediaError):
            wikipedia.reencode(b"<svg xmlns='http://www.w3.org/2000/svg'/>")


class FieldSettingTests(SimpleTestCase):
    def test_the_option_of_a_multiline_field(self):
        self.assertEqual(services.clean_config("textarea", {"format": "markdown"}), {"format": "markdown"})
        self.assertEqual(services.clean_config("textarea", {"format": "html"}), {})

    def test_the_template_check_knows_the_option_and_the_import(self):
        self.assertEqual(blueprints.check(TEMPLATE), [])
        broken = json.loads(json.dumps(TEMPLATE))
        broken["tables"][0]["fields"][3]["config"] = {"format": "html"}
        broken["tables"][0]["look"]["wikipedia"]["fields"]["text"] = "f_titel"
        problems = " ".join(template_check.check_untrusted(broken, reserved=set()))
        self.assertIn("html", problems)
        self.assertIn("falschen Art", problems)


# ---------------------------------------------------------------- the template

class TemplateTests(WikiTemplateMixin, AppTestCase):
    def test_a_database_template_with_articles_that_link(self):
        self.apply()
        kinds = {f.key: (f.type, f.config) for f in services.fields_of(self.wiki)}
        self.assertEqual(kinds["f_text"], ("textarea", {"format": "markdown"}))
        self.assertEqual(kinds["f_verweise"][1]["table"], "wiki_artikel")
        self.assertEqual(kinds["f_verlinkt_von"], ("backlink", {"link": "wiki_artikel.f_verweise"}))
        self.assertEqual((kinds["f_bilder"][0], kinds["f_dokumente"][0]), ("image", "file"))
        self.assertTrue(wikipedia.supports(self.wiki))
        welcome = Record.objects.get(table=self.wiki, title="Willkommen im Wiki")
        other = Record.objects.get(table=self.wiki, title="Wikipedia übernehmen")
        self.login(self.it)
        page = self.client.get(reverse("record_detail", args=["wiki_artikel", welcome.pk]))
        self.assertContains(page, f'<a href="/tabellen/wiki_artikel/{other.pk}/" class="md-wiki-local">Wikipedia übernehmen</a>', html=False)
        self.assertContains(page, "<strong>fett</strong>")
        self.assertContains(page, "In der Wikipedia suchen")  # an own article can take one over
        other_page = self.client.get(reverse("record_detail", args=["wiki_artikel", other.pk]))
        self.assertContains(other_page, "Willkommen im Wiki")  # "Verlinkt von"
        records = self.client.get(reverse("table_records", args=["wiki_artikel"]))
        self.assertContains(records, "Aus Wikipedia übernehmen")
        self.assertContains(records, "Neuer Artikel")

    def test_offered_for_a_new_database_only(self):
        self.login(self.it)
        self.assertNotContains(self.client.get(reverse("table_blueprints")), "Persönliches Wiki")
        SchoolSettings.load()
        SchoolSettings.objects.filter(pk=1).update(modules_off=["schulverwaltung"])
        self.assertContains(self.client.get(reverse("table_blueprints")), "Persönliches Wiki")

    def test_saving_answers_with_the_formatted_text(self):
        self.apply()
        record = self.article("Notiz")
        self.login(self.it)
        response = self.client.post(reverse("record_field", args=["wiki_artikel", record.pk, "f_text"]), {"value": "**neu** [[Willkommen im Wiki]]"})
        saved = json.loads(response["HX-Trigger"])["fieldSaved"]
        self.assertIn("<strong>neu</strong>", saved["html"])
        self.assertIn("md-wiki-local", saved["html"])
        plain = self.client.post(reverse("record_field", args=["wiki_artikel", record.pk, "f_titel"]), {"value": "Notiz 2"})
        self.assertNotIn("html", json.loads(plain["HX-Trigger"])["fieldSaved"])

    def test_the_field_page_switches_formatting(self):
        self.apply()
        self.login(self.it)
        field = Field.objects.get(table=self.wiki, key="f_notizen")
        self.client.post(reverse("table_field", args=["wiki_artikel", field.pk]), {"label": "Eigene Notizen", "in_grid": ""})
        field.refresh_from_db()
        self.assertEqual(field.config, {})
        self.client.post(reverse("table_field", args=["wiki_artikel", field.pk]), {"label": "Eigene Notizen", "format": "markdown"})
        field.refresh_from_db()
        self.assertEqual(field.config, {"format": "markdown"})

    def test_a_published_article_links_to_published_articles(self):
        from publish import render
        from publish.models import Publication

        self.apply()
        target = self.article("Spree")
        source = self.article("Berlin", "Am Fluss [[Spree]], nicht an der [[Elbe]].")
        publication = Publication.objects.create(name="Wiki", slug="wiki", language="de", role=Role.SCHULLEITUNG,
                                                 choice={"wiki_artikel": {"fields": ["f_titel", "f_text"]}})
        site = render.build(publication)
        page = site.read(f"wiki_artikel/{source.pk}.html").decode()
        self.assertIn(f'href="../wiki_artikel/{target.pk}.html" class="md-wiki-local"', page)
        self.assertIn('class="md-wiki-missing"', page)  # an article no one wrote


# ---------------------------------------------------------------- the import

class ImportTests(StandIn, WikiTemplateMixin, AppTestCase):
    def setUp(self):
        super().setUp()
        self.apply()
        self.login(self.it)

    def take_over(self):
        return self.client.post(reverse("wikipedia_import", args=["wiki_artikel"]), {"lang": "de", "id": "4711"})

    def test_search(self):
        page = self.client.get(reverse("wikipedia_search", args=["wiki_artikel"]), {"q": "Berlin", "sprache": "de"})
        self.assertContains(page, "Berlin-Mitte")
        content = page.content.decode()
        self.assertLess(content.index('data-id="4711"'), content.index('data-id="99"'))
        self.assertContains(page, "Hauptstadt Deutschlands")  # the description without its markup
        self.assertContains(page, reverse("wikipedia_thumb", args=["wiki_artikel"]))
        path, query, headers = FakeWikipedia.calls[0]
        self.assertEqual((query["gsrsearch"], query["format"]), ("Berlin", "json"))
        self.assertEqual(headers["User-Agent"], "DataFluss (+https://datafluss.de)")
        thumb = self.client.get(reverse("wikipedia_thumb", args=["wiki_artikel"]), {"u": f"{FakeWikipedia.base}/img/thumb.jpg"})
        self.assertEqual((thumb.status_code, thumb["Content-Type"]), (200, "image/jpeg"))
        self.assertEqual(self.client.get(reverse("wikipedia_thumb", args=["wiki_artikel"]), {"u": "https://evil.example/x.jpg"}).status_code, 404)

    def test_an_article_with_its_pictures_and_their_licences(self):
        response = self.take_over()
        record = Record.objects.get(table=self.wiki, title="Berlin")
        self.assertRedirects(response, reverse("record_detail", args=["wiki_artikel", record.pk]), fetch_redirect_response=False)
        values = record.values
        self.assertEqual(values["f_beschreibung"], "Hauptstadt Deutschlands")
        self.assertEqual(values["f_quelle"], "https://de.wikipedia.org/wiki/Berlin")
        self.assertEqual(values["f_wikipedia_id"], "de/4711")
        self.assertTrue(values["f_text"].startswith("**Berlin** ist die [[Hauptstadt]]"))
        self.assertTrue(values["f_abgleich"])
        credits = values["f_nachweise"]
        self.assertIn("CC BY-SA 4.0", credits)
        self.assertIn("action=history", credits)
        self.assertIn("Ada Fotografin", credits)
        self.assertIn("https://commons.wikimedia.org/wiki/File:Brandenburger_Tor_abends.jpg", credits)
        main = list(Attachment.objects.filter(record=record, field="f_hauptbild"))
        more = list(Attachment.objects.filter(record=record, field="f_bilder"))
        self.assertEqual((len(main), len(more)), (1, 1))
        self.assertTrue(main[0].name.startswith("berliner-fernsehturm-2019"))
        with main[0].file.open("rb") as stored, Image.open(stored) as image:
            self.assertEqual(max(image.size), wikipedia.MAX_SIDE)  # 2400 px from Wikimedia, scaled down here
        page = self.client.get(reverse("record_detail", args=["wiki_artikel", record.pk]))
        self.assertContains(page, "Mit Wikipedia aktualisieren")
        self.assertContains(page, 'href="https://de.wikipedia.org/wiki/Hauptstadt" class="md-wiki-external"')
        self.assertContains(page, "Ada Fotografin")

    def test_links_lead_to_the_wikis_own_articles(self):
        spree = self.article("Spree")
        self.take_over()
        record = Record.objects.get(table=self.wiki, title="Berlin")
        page = self.client.get(reverse("record_detail", args=["wiki_artikel", record.pk]))
        self.assertContains(page, f'href="/tabellen/wiki_artikel/{spree.pk}/" class="md-wiki-local"')

    def test_taking_the_same_article_twice(self):
        self.take_over()
        response = self.take_over()
        self.assertEqual(Record.objects.filter(table=self.wiki, title="Berlin").count(), 1)
        self.assertRedirects(response, reverse("record_detail", args=["wiki_artikel", Record.objects.get(title="Berlin").pk]), fetch_redirect_response=False)
        page = self.client.get(reverse("wikipedia_search", args=["wiki_artikel"]), {"q": "Berlin", "sprache": "de"})
        self.assertContains(page, "schon im Wiki")

    def test_refresh_keeps_what_is_the_users(self):
        self.take_over()
        record = Record.objects.get(table=self.wiki, title="Berlin")
        fields = {f.key: f for f in services.fields_of(self.wiki)}
        services.set_value(record, fields["f_text"], "verändert")
        services.set_value(record, fields["f_notizen"], "meine Notiz")
        response = self.client.post(reverse("wikipedia_refresh", args=["wiki_artikel", record.pk]))
        self.assertRedirects(response, reverse("record_detail", args=["wiki_artikel", record.pk]), fetch_redirect_response=False)
        record.refresh_from_db()
        self.assertTrue(record.values["f_text"].startswith("**Berlin**"))
        self.assertEqual(record.values["f_notizen"], "meine Notiz")
        self.assertEqual(Attachment.objects.filter(record=record, field="f_bilder").count(), 1)  # replaced, not added

    def test_an_own_article_takes_one_over(self):
        own = self.article("Berlin (meins)", "eigener Text")
        self.client.post(reverse("wikipedia_refresh", args=["wiki_artikel", own.pk]), {"lang": "de", "id": "4711"})
        own.refresh_from_db()
        self.assertEqual(own.values["f_wikipedia_id"], "de/4711")
        self.assertEqual(Record.objects.filter(table=self.wiki).count(), 3)  # the two samples and this one

    def test_an_article_wikipedia_no_longer_has(self):
        FakeWikipedia.missing = True
        response = self.take_over()
        self.assertRedirects(response, reverse("table_records", args=["wiki_artikel"]), fetch_redirect_response=False)
        self.assertFalse(Record.objects.filter(table=self.wiki, title="Berlin").exists())

    def test_without_the_right_to_edit(self):
        self.login(self.sl)
        Table.objects.filter(pk=self.wiki.pk).update(rights={Role.SCHULLEITUNG: "read"})
        self.assertEqual(self.client.get(reverse("wikipedia_search", args=["wiki_artikel"]), {"q": "x"}).status_code, 403)
        self.assertEqual(self.take_over().status_code, 403)

    def test_only_for_tables_that_take_articles(self):
        other = services.create_table("Notizen")
        self.assertEqual(self.client.get(reverse("wikipedia_search", args=[other.key]), {"q": "x"}).status_code, 404)

    def test_wikipedia_unreachable(self):
        with mock.patch.object(wikipedia, "API", "http://127.0.0.1:9/{lang}/w/api.php"):
            page = self.client.get(reverse("wikipedia_search", args=["wiki_artikel"]), {"q": "Berlin", "sprache": "de"})
        self.assertContains(page, "nicht erreichbar")

    def test_an_unknown_language_is_refused(self):
        with self.assertRaises(wikipedia.WikipediaError):
            wikipedia.call("xx", action="query")
        self.assertEqual(self.client.post(reverse("wikipedia_import", args=["wiki_artikel"]), {"lang": "xx", "id": "4711"}).status_code, 404)
