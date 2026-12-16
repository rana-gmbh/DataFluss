"""datafluss.de, the main page (home/): its own host on the same site, no cookies, the newest release from GitHub."""
import json
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings

from home import github
from home.checks import home_ready

HOST = "datafluss.localhost:8140"
RELEASE = {"version": "1.3.1", "date": "2026-11-18", "notes": "https://github.com/rana-gmbh/DataFluss/releases/tag/v1.3.1",
           "mac": "https://github.com/rana-gmbh/DataFluss/releases/download/v1.3.1/DataFluss-1.3.1.dmg",
           "windows": "https://github.com/rana-gmbh/DataFluss/releases/download/v1.3.1/DataFluss-1.3.1-setup.exe"}


class HomeTests(TestCase):
    def setUp(self):
        cache.clear()

    def get(self, path="/", **headers):
        return self.client.get(path, HTTP_HOST=HOST, **headers)

    def test_the_main_page_answers_on_its_own_host_without_cookies(self):
        with mock.patch.object(github, "_fetch", return_value=RELEASE):
            page = self.get(HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(page, "Die eigene Datenbank.")
        self.assertContains(page, RELEASE["mac"])
        self.assertContains(page, RELEASE["windows"])
        self.assertContains(page, "Version 1.3.1")
        self.assertEqual(dict(page.cookies), {})
        self.assertIn("script-src 'self'", page["Content-Security-Policy"])
        self.assertContains(page, "<img data-zoom ", count=8)  # every screenshot opens large (lightbox.js)
        self.assertContains(page, "https://apps.apple.com/app/id6846779672", count=3)  # top, iPhone and iPad, download
        self.assertContains(page, "shared/lightbox.js")
        english = self.get(HTTP_ACCEPT_LANGUAGE="en")
        self.assertContains(english, "Your own database.")
        # The template site keeps its own start page.
        self.assertContains(self.client.get("/", HTTP_ACCEPT_LANGUAGE="de"), "Fertige Datenbanken für DataFluss")

    def test_github_away_links_to_the_release_page(self):
        with mock.patch.object(github, "_fetch", side_effect=OSError("offline")):
            page = self.get()
        self.assertContains(page, github.RELEASES + "/latest")
        self.assertNotContains(page, "releases/download")

    def test_the_release_is_asked_once_an_hour(self):
        with mock.patch.object(github, "_fetch", return_value=RELEASE) as fetch:
            self.get()
            self.get()
        self.assertEqual(fetch.call_count, 1)

    def test_only_real_github_download_links_are_used(self):
        answer = {"tag_name": "v9.9.9", "published_at": "2027-01-01T00:00:00Z",
                  "assets": [{"name": "DataFluss-9.9.9.dmg", "browser_download_url": "https://evil.example/x.dmg"}]}
        with mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(answer).encode()
            found = github._fetch()
        self.assertEqual((found["version"], found["mac"]), ("9.9.9", ""))

    def test_downloads_show_their_size_and_the_share_picture_is_a_jpeg(self):
        answer = {"tag_name": "v9.9.9", "published_at": "2027-01-01T00:00:00Z", "assets": [
            {"name": "DataFluss-9.9.9.dmg", "size": 69278977,
             "browser_download_url": "https://github.com/rana-gmbh/DataFluss/releases/download/v9.9.9/DataFluss-9.9.9.dmg"},
            {"name": "DataFluss-9.9.9-setup.exe", "size": "big",
             "browser_download_url": "https://github.com/rana-gmbh/DataFluss/releases/download/v9.9.9/DataFluss-9.9.9-setup.exe"}]}
        with mock.patch("urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(answer).encode()
            found = github._fetch()
        self.assertEqual((found["mac_size"], found["windows_size"]), (69278977, 0))
        with mock.patch.object(github, "_fetch", return_value=found):
            page = self.get(HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(page, "66,1\xa0MB")
        self.assertContains(page, "share.jpg")
        self.assertContains(page, 'property="og:image:type" content="image/jpeg"')

    def test_the_english_page_has_its_own_address(self):
        with mock.patch.object(github, "_fetch", return_value=RELEASE):
            english = self.get("/en/", HTTP_ACCEPT_LANGUAGE="de")
            german = self.get("/", HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(english, "Your own database.")
        self.assertEqual(english["Content-Language"], "en")
        self.assertContains(english, 'rel="canonical" href="http://datafluss.localhost:8140/en/"')
        self.assertContains(german, 'rel="canonical" href="http://datafluss.localhost:8140/"')
        for page in (english, german):
            self.assertContains(page, 'hreflang="en" href="http://datafluss.localhost:8140/en/"')
            self.assertContains(page, 'hreflang="x-default" href="http://datafluss.localhost:8140/"')
        self.assertContains(german, "/sprache/en/?next=/en/")
        sitemap = self.get("/sitemap.xml").content.decode()
        self.assertIn("<loc>http://datafluss.localhost:8140/en/</loc>", sitemap)
        self.assertIn('hreflang="de"', sitemap)

    def test_www_redirects_and_the_catalog_urls_stay_on_their_host(self):
        answer = self.client.get("/vorlagen/x/", HTTP_HOST="www." + HOST)
        self.assertEqual((answer.status_code, answer["Location"]), (301, "http://datafluss.localhost:8140/vorlagen/x/"))
        self.assertEqual(self.get("/hochladen/").status_code, 404)  # the catalog lives on its own host
        self.assertEqual(self.get("/robots.txt").status_code, 200)
        self.assertEqual(self.get("/healthz/").status_code, 200)

    def test_the_language_links_work_here_too(self):
        answer = self.get("/sprache/en/?next=/")
        self.assertEqual((answer.status_code, answer["Location"]), (302, "/"))
        self.assertEqual(list(answer.cookies), ["dfweb_language"])

    def test_deploy_check(self):
        self.assertTrue({c.id for c in home_ready(None)} >= {"web.E201"})
        with override_settings(HOME_URL="https://datafluss.de", SITE_URL="https://templates.datafluss.de",
                               SITES_URL="https://databases.datafluss.de"):
            self.assertEqual(home_ready(None), [])
        with override_settings(HOME_URL="https://templates.datafluss.de", SITE_URL="https://templates.datafluss.de"):
            self.assertIn("web.E202", {c.id for c in home_ready(None)})


class HomeSitemapTests(TestCase):
    def test_robots_points_to_the_sitemap(self):
        from django.conf import settings
        from urllib.parse import urlsplit

        host = urlsplit(settings.HOME_URL).netloc
        self.assertIn("Sitemap:", self.client.get("/robots.txt", HTTP_HOST=host).content.decode())
        self.assertContains(self.client.get("/sitemap.xml", HTTP_HOST=host), "<loc>")
