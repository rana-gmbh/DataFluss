"""Fixes from the audit of 2026-11-30: reviewers' decisions hold, deleted accounts leave nothing behind, the
sign-in mail carries only a plain path."""
from pathlib import Path

from django.core import mail
from django.test import SimpleTestCase
from django.urls import reverse

from katalog import services
from katalog.models import Report, Template
from seiten import hosting
from seiten.models import Site

from .test_seiten import SitesCase
from .test_site import SiteCase, human


class ReviewerDecisionTests(SiteCase):
    def test_the_owner_cannot_show_a_template_a_reviewer_blocked(self):
        template = self.published()
        Report.objects.create(template=template, reason="Werbung")
        self.as_reviewer()
        self.client.post(reverse("review_report", args=[Report.objects.get().pk]), {"action": "hide_template"})
        template.refresh_from_db()
        self.assertTrue(template.withdrawn and template.blocked)

        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse("my_templates")), "vom Prüfer gesperrt")
        self.client.post(reverse("template_withdraw", args=[template.key]), {"action": "restore"})
        template.refresh_from_db()
        self.assertTrue(template.withdrawn)

    def test_an_owner_still_withdraws_and_restores_their_own(self):
        template = self.published()
        self.client.force_login(self.anna)
        self.client.post(reverse("template_withdraw", args=[template.key]))
        self.client.post(reverse("template_withdraw", args=[template.key]), {"action": "restore"})
        self.assertFalse(Template.objects.get(pk=template.pk).withdrawn)


class SignInMailTests(SiteCase):
    def test_next_never_adds_text_to_the_mail(self):
        self.client.post(reverse("login"), human({"email": "anna@example.org", "next": "/x\n\nIhr Konto wird gelöscht"}))
        body = mail.outbox[-1].body
        self.assertNotIn("gelöscht", body)
        self.client.post(reverse("login"), human({"email": "ben@example.org", "next": "/vorlagen/?q=a b"}))
        self.assertNotIn("q=a b", mail.outbox[-1].body)  # refused: spaces end a link in a mail


class SiteFilesTests(SitesCase):
    def test_a_deleted_account_takes_its_site_files_along(self):
        site, token = self.granted_site()
        self.api("put", "files/index.html", token, b"<p>ok</p>")
        folder = hosting.root(site)
        self.assertTrue((Path(folder) / "index.html").is_file())
        with self.captureOnCommitCallbacks(execute=True):
            services.forget_user(self.anna)
        self.assertFalse(Path(folder).exists())

    def test_a_site_switched_off_keeps_its_address_when_the_owner_deletes_it(self):
        site, token = self.granted_site()
        site.disabled = True
        site.save()
        self.client.force_login(self.anna)
        self.client.post(reverse("sites_action"), {"action": "delete", "site": site.pk})
        self.assertTrue(Site.objects.filter(pk=site.pk).exists())
        self.assertEqual(self.api("get", "site", token).status_code, 401)  # the old token is gone
        self.client.post(reverse("sites_action"), {"action": "create", "name": "Filmclub"})
        self.assertNotEqual(Site.objects.exclude(pk=site.pk).get().slug, site.slug)


class LargeFileTests(SitesCase):
    def test_a_file_larger_than_djangos_body_limit_is_stored(self):
        from django.test import override_settings

        site, token = self.granted_site()
        with override_settings(SITES_QUOTA_MB=10):
            answer = self.api("put", "files/_media/gross.pdf", token, b"x" * (3 * 1024 * 1024))
        self.assertEqual(answer.status_code, 201)
        self.assertEqual((Path(hosting.root(site)) / "_media" / "gross.pdf").stat().st_size, 3 * 1024 * 1024)


class LibraryPictureTests(SiteCase):
    def test_official_templates_get_their_screenshots_once(self):
        import tempfile
        from io import StringIO

        from django.core.management import call_command
        from PIL import Image

        folder = Path(tempfile.mkdtemp())
        for name in ("wiki-2", "wiki-1", "wiki-x", "termine-1"):
            Image.new("RGB", (2000, 1250), "teal").save(folder / f"{name}.webp", "WEBP")
        call_command("import_library", pictures=str(folder), stdout=StringIO())
        wiki = Template.objects.get(key="wiki").published
        self.assertEqual([(p.order, p.width) for p in wiki.pictures.all()], [(0, 1600), (1, 1600)])  # wiki-x is no screenshot
        first = wiki.pictures.first().uid
        out = StringIO()
        call_command("import_library", pictures=str(folder), stdout=out)
        self.assertIn("wiki 1: schon da\n", out.getvalue())
        self.assertEqual(Template.objects.get(key="wiki").published.pictures.first().uid, first)  # kept
        call_command("import_library", pictures=str(folder), replace_pictures=True, stdout=StringIO())
        self.assertNotEqual(Template.objects.get(key="wiki").published.pictures.first().uid, first)
        self.assertEqual(Template.objects.get(key="buecherei").published.pictures.count(), 0)
        # The screenshots open large on the page (the shared publish/static/publish/lightbox.js), not on a page of their own.
        page = self.client.get("/vorlagen/wiki/")
        self.assertContains(page, "data-zoom><img", count=2)
        self.assertContains(page, "shared/lightbox.js")


class ReviewerCodeTests(SiteCase):
    def test_a_code_counts_only_once(self):
        import pyotp

        secret = pyotp.random_base32()
        self.prue.totp_secret = secret
        self.prue.save()
        self.client.force_login(self.prue)
        code = pyotp.TOTP(secret).now()
        self.client.post(reverse("totp"), {"code": code})
        self.assertEqual(self.client.get(reverse("review_queue")).status_code, 200)
        self.client.logout()
        self.client.force_login(self.prue)
        self.assertContains(self.client.post(reverse("totp"), {"code": code}), "stimmt nicht")


class EnglishPagesTests(SiteCase):
    def test_a_template_page_in_english_shows_the_templates_english_names(self):
        from django.core.management import call_command
        from io import StringIO

        call_command("import_library", pictures=str(Path("/nonexistent")), stdout=StringIO())
        self.client.cookies["dfweb_language"] = "en"
        page = self.client.get(reverse("template_detail", args=["wiki"]), HTTP_ACCEPT_LANGUAGE="en").content.decode()
        self.assertIn("Articles", page)
        self.assertIn("Title", page)

    def test_the_websites_page_has_its_own_description(self):
        page = self.client.get(reverse("websites")).content.decode()
        self.assertIn("databases.datafluss.de veröffentlichen", page)
        self.assertNotIn("CC BY 4.0", page)


class ClientAddressTests(SimpleTestCase):
    def test_only_the_address_the_proxy_added_counts(self):
        from django.test import RequestFactory, override_settings

        from konten import limits

        request = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.9", REMOTE_ADDR="10.0.0.2")
        with override_settings(TRUST_PROXY=True):
            self.assertEqual(limits.client_ip(request), "203.0.113.9")
        with override_settings(TRUST_PROXY=False):
            self.assertEqual(limits.client_ip(request), "10.0.0.2")
