"""Fixes from the audit of 2026-11-30: each test is one way in that is now closed."""
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from core import hlc, sealed
from core.models import Role, SchoolSettings, User, UserRole
from people.models import Person
from sync import server
from sync.models import FieldVersion
from tables import formula as F, markdown


from .base import AppTestCase
from .test_formula import FormulaCase
from .test_sync_server import device_for, first_copy


class MarkdownTests(AppTestCase):
    def test_code_in_a_link_never_reaches_an_attribute(self):
        from html.parser import HTMLParser

        class Attributes(HTMLParser):
            def __init__(self):
                super().__init__()
                self.found = set()

            def handle_starttag(self, tag, attrs):
                self.found |= {(tag, name) for name, _value in attrs}

        for text in ('[x](https://a.com/`" onmouseover="alert(1)" x="`)',
                     '[[Foo `" autofocus onfocus="alert(1)`]]',
                     'https://a.com/`" onmouseover="alert(1)`'):
            with self.subTest(text=text):
                parser = Attributes()
                parser.feed(markdown.inline(text))
                self.assertLessEqual({name for _tag, name in parser.found}, {"href", "rel", "target", "class", "title"})

    def test_ordinary_links_and_code_still_work(self):
        self.assertEqual(markdown.inline("[a `b`](https://x.org) und `c`"),
                         '<a href="https://x.org" rel="noopener nofollow" target="_blank">a <code>b</code></a> und <code>c</code>')


class RoleTests(AppTestCase):
    def setUp(self):
        UserRole.objects.create(key="verwaltung", name="Verwaltung", areas={"home": "read"}, extras=["admin.users"])
        self.manager = User.objects.create_user("verwalter", password="x" * 14, role="verwaltung")
        UserRole.objects.create(key="leer", name="Leer", areas={"home": "read"})
        self.puppet = User.objects.create_user("puppe", password="x" * 14, role="leer")
        self.login(self.manager)

    def test_deleting_a_role_cannot_move_its_accounts_into_a_stronger_one(self):
        answer = self.client.post(reverse("role_delete", args=["leer"]), {"move_to": Role.SEKRETARIAT})
        self.assertEqual(answer.status_code, 403)
        self.assertEqual(User.objects.get(pk=self.puppet.pk).role, "leer")
        self.client.post(reverse("role_delete", args=["leer"]), {"move_to": "verwaltung"})  # one's own rights: fine
        self.assertEqual(User.objects.get(pk=self.puppet.pk).role, "verwaltung")

    def test_a_role_that_may_do_more_is_not_one_to_delete(self):
        self.assertEqual(self.client.post(reverse("role_delete", args=[Role.SEKRETARIAT]), {"move_to": "leer"}).status_code, 403)
        self.assertTrue(UserRole.objects.filter(key=Role.SEKRETARIAT).exists())

    def test_table_rights_count_when_giving_a_role(self):
        from core.views_roles import may_assign
        from tables import services

        table = services.create_table("Akten")
        table.rights = {"leer": "read"}
        table.save()
        self.assertFalse(may_assign(self.manager, "leer"))  # the manager cannot read that table
        table.rights = {"leer": "read", "verwaltung": "edit"}
        table.save()
        self.assertTrue(may_assign(self.manager, "leer"))

    def test_only_it_switches_two_factor_sign_in_off(self):
        SchoolSettings.objects.filter(pk=1).update(require_2fa=True)
        self.manager.totp_confirmed = True  # signed in with a code, as required while it is on
        self.manager.save()
        self.assertEqual(self.client.post(reverse("two_factor_switch"), {"action": "off"}).status_code, 403)
        self.assertTrue(SchoolSettings.load().require_2fa)


class MediaTests(AppTestCase):
    def setUp(self):
        self.root = Path(settings.MEDIA_ROOT)
        (self.root / "photos").mkdir(parents=True, exist_ok=True)
        (self.root / "photos" / "audit-lena.png").write_bytes(sealed.seal(b"png"))
        Person.objects.filter(pk=self.pupil.pk).update(photo="photos/audit-lena.png")
        UserRole.objects.create(key="personalbuero", name="Personalbüro", areas={"home": "read", "staff": "read"})
        self.office = User.objects.create_user("pb", password="x" * 14, role="personalbuero")

    def tearDown(self):
        (self.root / "photos" / "audit-lena.png").unlink(missing_ok=True)
        super().tearDown()

    def test_a_role_that_sees_only_staff_gets_no_pupil_photo(self):
        self.login(self.office)
        self.assertTrue(self.office.can("person.view"))
        self.assertEqual(self.client.get("/media/photos/audit-lena.png").status_code, 403)
        self.assertEqual(self.client.get(reverse("person_thumb", args=[self.pupil.pk])).status_code, 403)
        self.assertEqual(self.client.get("/media/.thumbs/anything.webp").status_code, 404)

    def test_who_sees_pupils_still_gets_it(self):
        self.login(self.sek)
        response = self.client.get("/media/photos/audit-lena.png")
        self.assertEqual(response.status_code, 200)
        response.close()


class SyncPushTests(AppTestCase):
    def setUp(self):
        self.device = device_for(self.sek)
        first_copy(self.device)
        self.base = FieldVersion.objects.get(record_id=self.pupil.pk, key="+").hlc

    def push(self, key, value, stamp=None, batch="b1"):
        return server.push(self.device, batch, [{"e": "people.person", "id": str(self.pupil.pk), "op": "set", "k": key, "val": value,
                                                 "v": stamp or hlc.tick(), "base": self.base}])

    def test_the_whole_custom_dictionary_cannot_pass_a_read_only_field(self):
        role = UserRole.objects.get(key=Role.SEKRETARIAT)
        role.fields = {"pupil": {"telefon": "read"}}
        role.save()
        Person.objects.filter(pk=self.pupil.pk).update(custom={"telefon": "030 1234"})
        self.push("custom", {"telefon": "0000"})
        self.assertEqual(Person.objects.get(pk=self.pupil.pk).custom.get("telefon"), "030 1234")

    def test_stamps_from_the_far_future_are_refused(self):
        answer = self.push("last_name", "Zukunft", stamp="999999999999999-00000-mac-test")
        self.assertEqual(answer["rejected"][0]["reason"], "clock")
        self.assertEqual(Person.objects.get(pk=self.pupil.pk).last_name, "Muster")
        self.assertFalse(hlc.acceptable("nonsense"))
        self.assertTrue(hlc.acceptable(hlc.tick()))

    def test_a_file_field_cannot_point_at_another_record_or_folder(self):
        other = Person.objects.create(kind="staff", first_name="Ute", last_name="Geheim", photo="photos/audit-ute.png")
        self.push("photo", "photos/audit-ute.png")
        self.assertEqual(Person.objects.get(pk=self.pupil.pk).photo.name, "")
        self.push("photo", "published/seite/index.html", batch="b2")
        self.assertEqual(Person.objects.get(pk=self.pupil.pk).photo.name, "")
        self.push("photo", "photos/audit-lena-neu.png", batch="b3")
        self.assertEqual(Person.objects.get(pk=self.pupil.pk).photo.name, "photos/audit-lena-neu.png")
        other.delete()

    def test_uploads_go_only_into_the_folders_of_file_fields(self):
        token = "mac-upload"
        device_for(self.it, node=token)
        from sync.views import schema

        bad = self.client.post("/sync/v1/media?name=published/seite/x.html", b"<script>", content_type="application/octet-stream",
                               HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_SCHULE_SCHEMA=schema(),
                               HTTP_X_DATAFLUSS_VERSION=settings.DATAFLUSS_VERSION)
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(default_storage.exists("published/seite/x.html"))


class PublishedFilesTests(AppTestCase):
    def setUp(self):
        self.media = tempfile.mkdtemp(prefix="audit-media-")
        self.override = override_settings(MEDIA_ROOT=self.media)
        self.override.enable()

    def tearDown(self):
        self.override.disable()
        shutil.rmtree(self.media, ignore_errors=True)
        super().tearDown()

    def test_published_pages_run_in_a_sandbox_and_record_files_only_download(self):
        from publish.views import _serve

        default_storage.save("site/index.html", ContentFile(b"<p>ok</p>"))
        default_storage.save("site/_media/abc.html", ContentFile(b"<script>"))
        default_storage.save("site/_media/abc.webp", ContentFile(b"RIFF"))
        def downloads(path):
            return _serve("site", path, indexable=False, private=True).get("Content-Disposition", "").startswith("attachment")

        page = _serve("site", "", indexable=False, private=True)
        self.assertIn("sandbox", page["Content-Security-Policy"])
        self.assertFalse(downloads(""))
        self.assertTrue(downloads("_media/abc.html"))
        self.assertFalse(downloads("_media/abc.webp"))

    def test_a_publication_shows_at_most_what_its_maker_may_give(self):
        from publish.models import Publication

        UserRole.objects.create(key="web", name="Web", areas={"home": "read"}, extras=["publish.manage"])
        maker = User.objects.create_user("web", password="x" * 14, role="web")
        publication = Publication.objects.create(name="Seite", slug="seite", role="web")
        self.login(maker)
        self.client.post(reverse("publication_detail", args=[publication.pk]), {"section": "settings", "name": "Seite", "role": Role.IT})
        self.assertEqual(Publication.objects.get(pk=publication.pk).role, "web")


class FormulaTests(FormulaCase):
    def test_huge_numbers_give_an_error_not_a_crash(self):
        for typed in ("round({Preis}, 100)", "{Erschienen} + 99999999"):
            with self.subTest(typed=typed):
                with self.assertRaises(F.FormulaError):
                    self.value(typed)


class ServerWithoutSchoolTests(AppTestCase):
    def test_the_first_account_of_a_server_without_schulverwaltung(self):
        User.objects.all().delete()
        with mock.patch("getpass.getpass", return_value="ein-langes-Passwort-2026"):
            call_command("create_admin", "chef", "--without-schulverwaltung", "--name", "Filmclub", stdout=StringIO())
        school = SchoolSettings.objects.get(pk=1)
        self.assertEqual((school.modules_off, school.name), (["schulverwaltung"], "Filmclub"))
        self.assertEqual(User.objects.get(username="chef").role, Role.IT)

    def test_not_on_a_database_that_has_accounts(self):
        from django.core.management.base import CommandError

        with mock.patch("getpass.getpass", return_value="ein-langes-Passwort-2026"), self.assertRaises(CommandError):
            call_command("create_admin", "noch", "--without-schulverwaltung", stdout=StringIO())


class PeopleRightsTests(AppTestCase):
    def setUp(self):
        from django.utils import timezone

        from devices.models import Asset, AssetCategory, Assignment

        UserRole.objects.create(key="klassenleitung", name="Klassenleitung", areas={"home": "read", "pupils": "read"},
                                fields={"pupil": {"email": "hidden"}})
        self.teacher = User.objects.create_user("kl", password="x" * 14, role="klassenleitung")
        asset = Asset.objects.create(category=AssetCategory.objects.create(name="Laptop", prefix="L"), number="L7", serial="SN-77")
        Assignment.objects.create(asset=asset, person=self.pupil, issued_at=timezone.now())
        self.login(self.teacher)

    def test_the_class_page_and_the_list_follow_the_role(self):
        page = self.client.get(reverse("class_detail", args=[self.group.pk])).content.decode()
        self.assertNotIn("lena@schule.example", page)
        self.assertNotIn("L7", page)
        rows = self.client.get(reverse("api_persons"), {"entity": "pupil"}).json()
        self.assertNotIn("device", rows[0])
        self.assertNotIn("serial", rows[0])

    def test_the_person_page_leaves_out_devices_and_guardians(self):
        for block in ("devices", "cases", "guardians"):
            with self.subTest(block=block):
                self.assertEqual(self.client.get(reverse("person_block", args=[self.pupil.pk, block])).status_code, 403)

    def test_it_still_sees_everything(self):
        self.login(self.it)
        page = self.client.get(reverse("class_detail", args=[self.group.pk])).content.decode()
        self.assertIn("lena@schule.example", page)
        self.assertIn("L7", page)


class ImportSessionTests(AppTestCase):
    def test_an_import_belongs_to_whoever_uploaded_it(self):
        from transfer.models import ImportSession

        session = ImportSession.objects.create(filename="liste.csv", entity="pupil", headers=["Nachname"], rows=[["Muster"]],
                                               user=self.it, mapping={}, match_key="")
        self.login(self.sek)
        self.assertEqual(self.client.get(reverse("transfer_mapping", args=[session.pk])).status_code, 404)
        self.client.post(reverse("transfer_discard", args=[session.pk]))
        self.assertTrue(ImportSession.objects.filter(pk=session.pk).exists())
        self.login(self.it)
        ImportSession.objects.filter(pk=session.pk).update(status=ImportSession.DONE)
        self.client.post(reverse("transfer_discard", args=[session.pk]))
        self.assertTrue(ImportSession.objects.filter(pk=session.pk).exists())  # its undo data stays


class SyncCommentAndViewTests(AppTestCase):
    def setUp(self):
        from core.models import SavedView
        from people.models import Comment

        self.device = device_for(self.sl)
        first_copy(self.device)
        self.theirs = Comment.objects.create(person=self.pupil, author=self.sek, text="Vom Sekretariat")
        self.shared = SavedView.objects.create(entity="pupil", name="Alle", owner=None, config={})

    def stamp(self):
        return hlc.tick()

    def test_a_device_changes_only_its_own_comments_and_views(self):
        from core.models import SavedView
        from people.models import Comment

        server.push(self.device, "b1", [
            {"e": "people.comment", "id": str(self.theirs.pk), "op": "set", "k": "text", "val": "geändert", "v": self.stamp(), "base": ""},
            {"e": "core.savedview", "id": str(self.shared.pk), "op": "set", "k": "name", "val": "Meins", "v": self.stamp(), "base": ""},
        ])
        self.assertEqual(Comment.objects.get(pk=self.theirs.pk).text, "Vom Sekretariat")
        self.assertEqual(SavedView.objects.get(pk=self.shared.pk).name, "Alle")

    def test_a_new_comment_only_in_ones_own_name(self):
        import uuid

        from people.models import Comment

        forged, own = uuid.uuid4(), uuid.uuid4()
        for pk, author, batch in ((forged, self.sek.pk, "b2"), (own, self.sl.pk, "b3")):
            stamp = self.stamp()
            server.push(self.device, batch, [{"e": "people.comment", "id": str(pk), "op": "upsert", "v": {"+": stamp},
                                              "f": {"person": str(self.pupil.pk), "author": author, "text": "Hallo"}}])
        self.assertFalse(Comment.objects.filter(pk=forged).exists())
        self.assertTrue(Comment.objects.filter(pk=own).exists())


class HardeningTests(AppTestCase):
    def test_an_unpacked_module_runs_only_signed_code(self):
        from schule import bundles

        from .test_bundles import BundleCase, make_bundle

        case = BundleCase()
        case.setUp()
        try:
            make_bundle(case.folder)
            bundles.load(built_in=lambda name: False)
            unpacked = case.folder / "zeugnisbuch" / bundles.platform_version()
            cache = unpacked / "zeugnisbuch" / "__pycache__"
            cache.mkdir(exist_ok=True)
            (cache / "apps.cpython-314.pyc").write_bytes(b"planted")
            bundles.reset()
            self.assertIn("zeugnisbuch", bundles.load(built_in=lambda name: False))
            self.assertFalse(cache.exists())  # bytecode is made again from the checked sources
            (unpacked / "zeugnisbuch" / "extra.py").write_text("import os")
            bundles.reset()
            self.assertEqual(bundles.load(built_in=lambda name: False), {})
        finally:
            for cleanup in reversed(case._cleanups):
                cleanup[0](*cleanup[1], **cleanup[2])

    def test_the_catalog_follows_no_redirect_elsewhere(self):
        from tables import catalog

        handler = catalog._SameSite()
        with self.assertRaises(catalog.CatalogError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://169.254.169.254/latest/")

    def test_publishing_refuses_pictures_made_to_exhaust_memory(self):
        from io import BytesIO
        from types import SimpleNamespace

        from PIL import Image

        from publish import snapshot

        huge = BytesIO()
        Image.new("1", (9000, 9000)).save(huge, "PNG")  # tiny file, 81 million pixels
        attachment = SimpleNamespace(name="bombe.png", file=SimpleNamespace(open=lambda mode: BytesIO(huge.getvalue())))
        with self.assertRaises(ValueError):
            snapshot._make(attachment, 1600)


class NetGuardTests(AppTestCase):
    def test_a_server_never_connects_to_link_local_or_metadata_addresses(self):
        from core import netguard

        for address in ("169.254.169.254", "fe80::1", "fd00:ec2::254", "::ffff:169.254.169.254"):
            with self.subTest(address=address), self.assertRaises(netguard.Blocked):
                netguard.check_address(address)
        for address in ("10.0.0.5", "192.168.1.20", "127.0.0.1", "93.184.216.34"):  # a local model, a NAS: fine
            netguard.check_address(address)

    def test_the_check_runs_on_the_connection_itself(self):
        import socket
        import threading
        import urllib.request

        from core import netguard

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        threading.Thread(target=lambda: server.accept()[0].sendall(b"HTTP/1.1 204 No Content\r\n\r\n"), daemon=True).start()
        url = f"http://127.0.0.1:{server.getsockname()[1]}/"
        with mock.patch.object(netguard, "check_address", side_effect=netguard.Blocked("blocked")) as checked:
            with self.assertRaises(OSError):
                netguard.urlopen(urllib.request.Request(url), 5)
        checked.assert_called_once_with("127.0.0.1")
        server.close()


class SmallThingsTests(AppTestCase):
    def test_favicon_ico_leads_to_the_app_icon(self):
        answer = self.client.get("/favicon.ico")
        self.assertEqual(answer.status_code, 301)
        self.assertIn("img/app-192", answer["Location"])

    def test_the_missing_backup_password_says_what_to_do(self):
        from archive import nightly

        with mock.patch.object(nightly, "is_set_up", return_value=False):
            self.assertIn("Umgebungsvariable BACKUP_PASSWORD", nightly.summary()["text"])


from .test_tables_links import LinkCase  # noqa: E402


class SyncDeleteTests(LinkCase):
    """A deleted record is gone before the scope check after a push, so deletions are checked on their own."""

    def test_a_device_deletes_only_what_it_may_change(self):
        from tables import links
        from tables.models import Link

        links.set_targets(self.loan, self.book, [str(self.momo.pk)])
        links.set_targets(self.loan, self.readers, [str(self.pupil.pk)])
        role = UserRole.objects.get(key=Role.SEKRETARIAT)
        role.fields = {"table:ausleihen": {"f_buch": "read"}}
        role.save()
        device = device_for(User.objects.get(pk=self.sek.pk))
        first_copy(device)
        fixed = links.link_id(self.loan.pk, "f_buch")
        free = links.link_id(self.loan.pk, "f_leser", self.pupil.pk)
        answer = server.push(device, "b1", [{"e": "tables.link", "id": str(pk), "op": "delete", "v": hlc.tick()} for pk in (fixed, free)])
        self.assertTrue(Link.objects.filter(pk=fixed).exists())
        self.assertFalse(Link.objects.filter(pk=free).exists())
        self.assertEqual([r["id"] for r in answer["rejected"]], [str(fixed)])


class SyncSearchWordsTests(AppTestCase):
    """A device knows only the fields its role sees, so the server keeps the search words of all fields."""

    def test_pushed_search_words_do_not_replace_the_servers(self):
        from core.context_user import set_current_user
        from tables import services
        from tables.models import Record

        set_current_user(self.it)
        table = services.create_table("Bücher")
        services.create_field(table, "Intern", "text")
        services.set_rights(table, {Role.SEKRETARIAT: "edit"})
        momo = services.create_record(table, {"f_name": "Momo", "f_intern": "Lieblingsbuch"})
        set_current_user(None)
        role = UserRole.objects.get(key=Role.SEKRETARIAT)
        role.fields = {"table:buecher": {"f_intern": "hidden"}}
        role.save()
        device = device_for(User.objects.get(pk=self.sek.pk))
        first_copy(device)
        base = FieldVersion.objects.get(record_id=momo.pk, key="+").hlc
        server.push(device, "b1", [
            {"e": "tables.record", "id": str(momo.pk), "op": "set", "k": "search_text", "val": "momo", "v": hlc.tick(), "base": base},
            {"e": "tables.record", "id": str(momo.pk), "op": "set", "k": "values.f_name", "val": "Momo Neu", "v": hlc.tick(), "base": base},
        ])
        momo = Record.objects.get(pk=momo.pk)
        self.assertEqual(momo.values["f_name"], "Momo Neu")
        self.assertIn("momo neu", momo.search_text)
        self.assertIn("lieblingsbuch", momo.search_text)
