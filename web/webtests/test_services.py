"""datafluss.de/service: what Rana GmbH offers around DataFluss, and the enquiry form that sends a mail."""
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings

from home import github
from konten import limits

from .test_home import HOST, RELEASE
from .test_site import human

ENQUIRY = {"name": "Anna Beispiel", "organisation": "Beispiel e. V.", "email": "anna@example.org", "phone": "0341 123",
           "topic": "replace", "message": "Wir möchten unser altes CRM ablösen und suchen jemanden, der das übernimmt."}


@override_settings(SERVICE_NOTIFY=["service@example.org"])
class ServicesTests(TestCase):
    def setUp(self):
        cache.clear()

    def get(self, path="/service/", **headers):
        return self.client.get(path, HTTP_HOST=HOST, **headers)

    def post(self, data, path="/service/", **headers):
        return self.client.post(path, data, HTTP_HOST=HOST, **headers)

    def test_the_main_page_points_to_the_service_page(self):
        with mock.patch.object(github, "_fetch", return_value=RELEASE):
            page = self.get("/", HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(page, "Service der Rana GmbH")
        self.assertContains(page, 'href="/service/"')
        self.assertEqual(dict(page.cookies), {})

    def test_the_page_answers_in_both_languages_without_cookies(self):
        german = self.get(HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(german, "Hosting und Wartung Ihrer DataFluss-Datenbanken")
        self.assertContains(german, "service@example.org")  # the direct address beside the form
        self.assertContains(german, 'rel="canonical" href="http://datafluss.localhost:8140/service/"')
        self.assertContains(german, "/sprache/en/?next=/en/service/")
        self.assertEqual(dict(german.cookies), {})
        english = self.get("/en/service/", HTTP_ACCEPT_LANGUAGE="de")
        self.assertContains(english, "Hosting and maintenance of your DataFluss databases")
        self.assertEqual(english["Content-Language"], "en")
        self.assertContains(english, 'rel="canonical" href="http://datafluss.localhost:8140/en/service/"')
        sitemap = self.get("/sitemap.xml").content.decode()
        self.assertIn("<loc>http://datafluss.localhost:8140/service/</loc>", sitemap)
        self.assertIn("<loc>http://datafluss.localhost:8140/en/service/</loc>", sitemap)

    def test_an_enquiry_becomes_one_mail_with_reply_to(self):
        answer = self.post(human(ENQUIRY))
        self.assertEqual((answer.status_code, answer["Location"]), (302, "/service/?gesendet=1#kontakt"))
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["service@example.org"])
        self.assertEqual(sent.reply_to, ["anna@example.org"])
        self.assertEqual(sent.subject, "Anfrage über datafluss.de: Ein altes oder teures System ablösen")
        for text in ("Anna Beispiel", "Beispiel e. V.", "0341 123", "altes CRM ablösen"):
            self.assertIn(text, sent.body)
        thanks = self.get("/service/?gesendet=1")
        self.assertContains(thanks, "Ihre Anfrage ist angekommen")
        self.assertNotContains(thanks, "<form")
        # The English page sends back to the English page.
        answer = self.post(human(ENQUIRY), "/en/service/")
        self.assertEqual(answer["Location"], "/en/service/?gesendet=1#kontakt")

    def test_missing_or_wrong_fields_show_the_form_again_with_what_was_typed(self):
        answer = self.post(human({**ENQUIRY, "email": "keine-adresse", "message": "kurz", "topic": "nonsense"}))
        self.assertEqual(answer.status_code, 400)
        self.assertContains(answer, "gültige E-Mail-Adresse", status_code=400)
        self.assertContains(answer, "ein paar Sätzen", status_code=400)
        self.assertContains(answer, "worum es geht", status_code=400)
        self.assertContains(answer, 'value="Anna Beispiel"', status_code=400)
        self.assertEqual(len(mail.outbox), 0)

    def test_bots_and_hasty_senders_send_nothing(self):
        self.post(human({**ENQUIRY, "website": "http://spam.example"}))  # the trap field
        self.post({**ENQUIRY, "stamp": limits.form_stamp()})  # too quick
        self.post(ENQUIRY)  # no stamp at all
        self.assertEqual(len(mail.outbox), 0)

    def test_an_address_may_send_five_a_day(self):
        for _ in range(5):
            self.post(human(ENQUIRY))
        answer = self.post(human(ENQUIRY))
        self.assertContains(answer, "schon viele Anfragen", status_code=400)
        self.assertEqual(len(mail.outbox), 5)

    def test_the_deploy_check_wants_an_address(self):
        from konten.checks import site_ready

        with override_settings(SERVICE_NOTIFY=[]):
            self.assertIn("web.W003", {c.id for c in site_ready(None)})
