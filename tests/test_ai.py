"""AI in DataFluss (docs/AI-PLAN.md): switches, rights, the tools, undo, the MCP server over HTTP and stdio, the
settings page and the assistant against stand-in provider servers."""
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from django.test import override_settings
from django.urls import reverse

from ai import assistant, mcp, providers, recorder, tools
from ai.models import AccessToken, Change, Connection, Conversation
from archive import snapshot
from core import fieldtypes as ft
from core.context_user import set_current_user
from core.models import AuditEvent, Role, SchoolSettings, User, UserRole
from sync.server import _school_payload
from tables import services
from tables.models import Field, Record, Table

from .base import AppTestCase

TEMPLATE = {
    "title": "Schallplatten",
    "tables": [
        {"key": "platten", "name": "Platten", "icon": "star", "title_field": "f_titel", "fields": [
            {"key": "f_titel", "label": "Titel", "type": "text", "required": True},
            {"key": "f_jahr", "label": "Jahr", "type": "number"},
            {"key": "f_genre", "label": "Genre", "type": "choice", "options": [{"value": "Jazz"}, {"value": "Rock"}]},
            {"key": "f_kuenstler", "label": "Künstler", "type": "link", "config": {"target": "record", "table": "kuenstler"}},
            {"key": "f_alter", "label": "Alter", "type": "formula", "config": {"expression": "2026 - {f_jahr}"}},
        ]},
        {"key": "kuenstler", "name": "Künstler", "icon": "users", "fields": [{"key": "f_name", "label": "Name", "type": "text"}]},
    ],
    "views": [{"table": "platten", "name": "Neueste", "config": {"sort": [{"column": "f_jahr", "dir": "desc"}]}}],
    "demo": {"kuenstler": [{"f_name": "Miles Davis"}], "platten": [{"f_titel": "Kind of Blue", "f_jahr": 1959, "f_kuenstler": "Miles Davis"}]},
}


def switch(on=True, rows=False):
    SchoolSettings.load()
    SchoolSettings.objects.filter(pk=1).update(ai_enabled=on, ai_rows=rows)


class AiCase(AppTestCase):
    def setUp(self):
        switch(True)
        self.ctx = tools.Context(user=User.objects.get(pk=self.it.pk))

    def call(self, tool_name, **args):
        set_current_user(self.ctx.user)
        return tools.call(self.ctx, tool_name, args)


class SwitchAndRightsTests(AiCase):
    def test_off_by_default_and_nothing_shows(self):
        SchoolSettings.objects.all().delete()
        self.assertFalse(SchoolSettings.load().ai_enabled)
        self.assertFalse(SchoolSettings.load().ai_rows)
        self.login(self.it)
        self.assertEqual(self.client.post(reverse("ai_mcp"), "{}", content_type="application/json").status_code, 404)
        self.assertEqual(self.client.get(reverse("ai_assistant")).status_code, 404)
        self.assertNotIn(f'href="{reverse("ai_assistant")}"', self.client.get(reverse("settings_home")).content.decode())
        self.assertEqual(self.client.get(reverse("ai_settings")).status_code, 200)  # where it can be switched on
        with self.assertRaises(tools.Denied):
            self.call("describe_database")

    def test_only_it_by_default(self):
        self.assertTrue(self.it.can("ai.use"))
        self.assertFalse(User.objects.get(pk=self.sek.pk).can("ai.use"))
        with self.assertRaises(tools.Denied):
            tools.call(tools.Context(user=User.objects.get(pk=self.sek.pk)), "describe_database", {})
        self.login(self.it)
        self.assertIn(f'href="{reverse("ai_assistant")}"', self.client.get(reverse("settings_home")).content.decode())

    def test_switch_page_and_sync_payload(self):
        switch(False)
        self.login(self.it)
        self.client.post(reverse("ai_switch"), {"ai_rows": "1"})  # records need AI itself
        self.assertFalse(SchoolSettings.load().ai_rows)
        self.client.post(reverse("ai_switch"), {"ai_enabled": "1", "ai_rows": "1"})
        school = SchoolSettings.load()
        self.assertTrue(school.ai_enabled and school.ai_rows)
        self.assertTrue(_school_payload()["ai_enabled"])
        self.assertEqual(AuditEvent.objects.filter(action="settings", summary__startswith="KI eingeschaltet").count(), 1)

    def test_keys_tokens_and_history_stay_out_of_backups(self):
        for name in ("ai.connection", "ai.accesstoken", "ai.conversation", "ai.change"):
            self.assertIn(name, snapshot.LEFT_OUT)
        self.assertFalse({"ai.connection", "ai.accesstoken"} & {m._meta.label_lower for m in snapshot._models()})


class DesignToolTests(AiCase):
    def test_describe_and_create_table_with_fields(self):
        result = self.call("create_table", name="Bücher", section="Bibliothek", icon="book", access="read",
                           fields=[{"label": "Autor", "type": "text"}, {"label": "Status", "type": "choice", "options": ["Da", "Verliehen"]}])
        table = Table.objects.get(key=result["table"])
        self.assertEqual((table.section, table.icon), ("Bibliothek", "book"))
        self.assertEqual(table.rights[Role.SEKRETARIAT], "read")
        self.assertEqual([f.key for f in services.fields_of(table)], ["f_name", "f_autor", "f_status"])
        overview = self.call("describe_database")
        self.assertEqual(overview["tables"][0]["key"], "buecher")
        self.assertFalse(overview["records_access"])
        self.assertTrue(Change.objects.filter(tool="create_table").exists())
        self.assertTrue(AuditEvent.objects.filter(action="ai", summary__contains="Bücher").exists())

    def test_dry_run_saves_nothing(self):
        result = self.call("create_table", name="Probe", dry_run=True)
        self.assertTrue(result["dry_run"])
        self.assertFalse(Table.objects.exists())
        self.assertFalse(Change.objects.exists())

    def test_fields_links_formulas_and_mistakes(self):
        self.call("create_table", name="Autoren")
        self.call("create_table", name="Bücher")
        self.call("add_field", table="Bücher", label="Preis", type="number", config={"decimals": 2, "unit": "€"})
        self.call("add_field", table="buecher", label="Autor", type="link", config={"target": "autoren", "reverse": "Bücher"})
        field = Field.objects.get(table__key="buecher", key="f_autor")
        self.assertEqual(field.config["table"], "autoren")
        self.assertTrue(Field.objects.filter(table__key="autoren", type="backlink").exists())
        self.call("add_field", table="buecher", label="Brutto", type="formula", config={"expression": "{Preis} * 1.07"})
        self.assertEqual(Field.objects.get(key="f_brutto").config["expression"], "{f_preis} * 1.07")
        self.assertEqual(self.call("check_formula", table="buecher", expression="{Preis} > 10")["result"], "bool")
        with self.assertRaisesMessage(tools.ToolError, "Formel"):
            self.call("add_field", table="buecher", label="Kaputt", type="formula", config={"expression": "{Gibtsnicht} + 1"})
        with self.assertRaisesMessage(tools.ToolError, "Unknown table"):
            self.call("add_field", table="nirgends", label="X", type="text")
        with self.assertRaisesMessage(tools.ToolError, "Unknown arguments"):
            self.call("add_field", table="buecher", label="X", type="text", colour="red")

    def test_update_order_rights_page_and_view(self):
        self.call("create_table", name="Bücher", fields=[{"label": "Status", "type": "choice", "options": ["Da"]}, {"label": "ISBN", "type": "text"}])
        self.call("update_field", table="buecher", field="Status", label="Zustand", options=["Da", {"value": "Verliehen", "color": "#ff0000"}], required=True)
        status = Field.objects.get(key="f_status")
        self.assertEqual((status.label, status.required, status.options[1]["color"]), ("Zustand", True, "#ff0000"))
        self.call("update_field", table="buecher", field="f_isbn", type="number")
        self.assertEqual(Field.objects.get(key="f_isbn").type, "number")
        self.call("order_fields", table="buecher", fields=["f_isbn", "f_name", "f_status"])
        self.assertEqual([f.key for f in services.fields_of(Table.objects.get(key="buecher"))], ["f_isbn", "f_name", "f_status"])
        self.call("set_table_rights", table="buecher", rights={Role.SEKRETARIAT: "edit"})
        with self.assertRaisesMessage(tools.ToolError, "Unknown roles"):
            self.call("set_table_rights", table="buecher", rights={"chef": "edit"})
        tree = {"tabs": [{"id": "t1", "title": "Buch", "sections": [{"id": "s1", "title": "", "items": [{"type": "field", "field": "f_name", "w": 12}]}]}]}
        self.assertEqual(self.call("set_record_page", table="buecher", tree=tree)["version"], 2)
        with self.assertRaises(tools.ToolError):
            self.call("set_record_page", table="buecher", tree={"tabs": [{"id": "t1", "sections": [{"id": "s1", "items": [{"type": "field", "field": "f_gibtsnicht"}]}]}]})
        self.call("save_view", table="buecher", name="Verliehen", config={"filters": {"f_status": ["Verliehen"]}})
        self.assertEqual(self.call("get_table", table="buecher")["views"][0]["name"], "Verliehen")
        self.call("archive_field", table="buecher", field="f_isbn")
        self.assertTrue(Field.objects.get(key="f_isbn").archived)
        with self.assertRaisesMessage(tools.ToolError, "names the records"):
            self.call("archive_field", table="buecher", field="f_name")

    def test_options_in_use_stay(self):
        self.call("create_table", name="Bücher", fields=[{"label": "Status", "type": "choice", "options": ["Da", "Weg"]}])
        services.create_record(Table.objects.get(key="buecher"), {"f_name": "Momo", "f_status": "Weg"})
        with self.assertRaisesMessage(tools.ToolError, "Weg"):
            self.call("update_field", table="buecher", field="f_status", options=["Da"])

    def test_template_check_then_apply(self):
        checked = self.call("create_tables_from_template", template=TEMPLATE)
        self.assertTrue(checked["ok"])
        self.assertEqual(len(checked["would_create"]["tables"]), 2)
        self.assertFalse(Table.objects.exists())
        self.call("create_tables_from_template", template=TEMPLATE, apply=True)
        platten = Table.objects.get(key="platten")
        self.assertIsNone(platten.template)  # the database's own tables, not a template's
        record = Record.objects.get(table=platten)
        self.assertEqual(record.title, "Kind of Blue")
        self.assertEqual(self.call("get_table", table="platten")["views"][0]["name"], "Neueste")
        again = self.call("create_tables_from_template", template=TEMPLATE)
        self.assertFalse(again["ok"])
        self.assertIn("exist already", " ".join(again["problems"]))
        bad = self.call("create_tables_from_template", template={"title": "X", "tables": [{"key": "Böse Taste", "name": "X", "fields": []}]})
        self.assertFalse(bad["ok"])

    def test_export_is_the_template_format(self):
        self.call("create_tables_from_template", template=TEMPLATE, apply=True)
        exported = self.call("export_tables", tables=["platten", "kuenstler"])
        self.assertEqual({t["key"] for t in exported["template"]["tables"]}, {"platten", "kuenstler"})
        self.assertNotIn("demo", exported["template"])  # records only with the second switch
        self.assertIn("field_types", self.call("guide", topic="templates")["text"] + "field_types")


class UndoTests(AiCase):
    def test_undo_creation_and_change(self):
        made = self.call("create_tables_from_template", template=TEMPLATE, apply=True)
        renamed = self.call("update_field", table="platten", field="f_jahr", label="Erscheinungsjahr")
        self.assertEqual(Field.objects.get(table__key="platten", key="f_jahr").label, "Erscheinungsjahr")
        with self.assertRaisesMessage(tools.ToolError, "späte"):
            self.call("undo_change", id=made["change_id"])  # the later change builds on it
        self.call("undo_change", id=renamed["change_id"])
        self.assertEqual(Field.objects.get(table__key="platten", key="f_jahr").label, "Jahr")
        self.call("undo_change", id=made["change_id"])
        self.assertFalse(Table.objects.filter(key__in=["platten", "kuenstler"]).exists())
        self.assertFalse(Record.everything.exists())
        self.assertEqual(Change.objects.filter(undone_at__isnull=False).count(), 2)

    def test_refused_after_someone_changed_it(self):
        made = self.call("create_table", name="Bücher")
        table = Table.objects.get(key="buecher")
        table.description = "von Hand"
        table.save()
        with self.assertRaisesMessage(tools.ToolError, "geändert"):
            self.call("undo_change", id=made["change_id"])

    def test_record_page_undo_brings_back_the_old_version(self):
        from masks.models import Mask

        self.call("create_table", name="Bücher")
        tree = {"tabs": [{"id": "t1", "title": "Alt", "sections": [{"id": "s1", "title": "", "items": [{"type": "field", "field": "f_name", "w": 6}]}]}]}
        self.call("set_record_page", table="buecher", tree=tree)
        tree["tabs"][0]["title"] = "Neu"
        changed = self.call("set_record_page", table="buecher", tree=tree)
        mask = Mask.objects.get(table__key="buecher")
        self.assertEqual(mask.published.tree["tabs"][0]["title"], "Neu")
        self.call("undo_change", id=changed["change_id"])
        mask = Mask.objects.get(table__key="buecher")
        self.assertEqual(mask.published.tree["tabs"][0]["title"], "Alt")

    def test_undo_page(self):
        made = self.call("create_table", name="Bücher")
        self.login(self.it)
        self.client.post(reverse("ai_change_undo", args=[made["change_id"]]))
        self.assertFalse(Table.objects.filter(key="buecher").exists())


class RecordToolTests(AiCase):
    def setUp(self):
        super().setUp()
        self.call("create_tables_from_template", template=TEMPLATE, apply=True)

    def test_refused_without_the_second_switch(self):
        with self.assertRaisesMessage(tools.Denied, "Datensätze"):
            self.call("list_records", table="platten")
        self.assertNotIn("list_records", [t.name for t in tools.available(self.ctx)])

    def test_create_list_update_delete(self):
        switch(True, rows=True)
        made = self.call("create_records", table="platten", records=[
            {"Titel": "A Love Supreme", "f_jahr": 1965, "f_genre": "Jazz", "f_kuenstler": "Miles Davis"}])
        record = Record.objects.get(pk=made["created"][0]["id"])
        self.assertEqual(str(record.values["f_jahr"]), "1965")
        listed = self.call("list_records", table="platten", search="supreme")
        self.assertEqual(listed["total"], 1)
        values = listed["records"][0]["values"]
        self.assertEqual(values["f_kuenstler"][0]["title"], "Miles Davis")
        self.assertEqual(values["f_alter"], "61")
        self.call("update_records", table="platten", updates=[{"id": str(record.pk), "values": {"f_genre": "Rock"}}])
        self.assertEqual(Record.objects.get(pk=record.pk).values["f_genre"], "Rock")
        with self.assertRaisesMessage(tools.ToolError, "Record 1"):
            self.call("create_records", table="platten", records=[{"f_genre": "Klassik", "f_titel": "X"}])
        with self.assertRaisesMessage(tools.ToolError, "cannot be set"):
            self.call("create_records", table="platten", records=[{"f_alter": "3"}])
        self.call("delete_records", table="platten", ids=[str(record.pk)])
        self.assertIsNotNone(Record.everything.get(pk=record.pk).deleted_at)

    def test_hidden_fields_and_rights_of_another_role(self):
        switch(True, rows=True)
        role = UserRole.objects.get(key=Role.SEKRETARIAT)
        role.extras = [*role.extras, "ai.use"]
        role.fields = {"table:platten": {"f_jahr": "hidden"}}
        role.save()
        office = User.objects.get(pk=self.sek.pk)
        ctx = tools.Context(user=office)
        with self.assertRaisesMessage(tools.ToolError, "Unknown table"):
            tools.call(ctx, "list_records", {"table": "platten"})  # no right on the table yet
        services.set_rights(Table.objects.get(key="platten"), {Role.SEKRETARIAT: "read"})
        record = tools.call(ctx, "list_records", {"table": "platten"})["records"][0]
        self.assertNotIn("f_jahr", record["values"])
        with self.assertRaises(tools.Denied):
            tools.call(ctx, "create_records", {"table": "platten", "records": [{"f_titel": "X"}]})
        with self.assertRaises(tools.Denied):
            tools.call(ctx, "add_field", {"table": "platten", "label": "X", "type": "text"})  # no "Tabellen gestalten"

    def test_secrets_are_masked(self):
        switch(True, rows=True)
        self.call("add_field", table="kuenstler", label="PIN", type="secret")
        record = Record.objects.get(table__key="kuenstler")
        services.set_value(record, Field.objects.get(table__key="kuenstler", key="f_pin"), "4711")
        shown = self.call("get_record", table="kuenstler", id=str(record.pk))
        self.assertEqual(shown["values"]["f_pin"], ft.MASKED)
        self.assertNotIn("4711", json.dumps(shown))


class McpTests(AiCase):
    def setUp(self):
        super().setUp()
        self.row, self.token = AccessToken.issue(self.it, "Claude Desktop")

    def rpc(self, method, params=None, token=None, msg_id=1):
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if msg_id is not None:
            body["id"] = msg_id
        return self.client.post(reverse("ai_mcp"), json.dumps(body), content_type="application/json",
                                HTTP_AUTHORIZATION=f"Bearer {token or self.token}")

    def test_handshake_list_and_call(self):
        init = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test"}}).json()
        self.assertEqual(init["result"]["serverInfo"]["name"], "datafluss")
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(self.rpc("notifications/initialized", msg_id=None).status_code, 202)
        names = [t["name"] for t in self.rpc("tools/list").json()["result"]["tools"]]
        self.assertIn("create_tables_from_template", names)
        self.assertNotIn("list_records", names)
        made = self.rpc("tools/call", {"name": "create_table", "arguments": {"name": "Bücher"}}).json()["result"]
        self.assertFalse(made["isError"])
        self.assertEqual(made["structuredContent"]["table"], "buecher")
        self.assertEqual(Change.objects.get().user, self.it)
        wrong = self.rpc("tools/call", {"name": "add_field", "arguments": {"table": "buecher", "label": "X", "type": "zauber"}}).json()["result"]
        self.assertTrue(wrong["isError"])
        self.assertEqual(self.rpc("nonsense").json()["error"]["code"], mcp.METHOD_NOT_FOUND)
        self.assertIsNotNone(AccessToken.objects.get(pk=self.row.pk).last_used)

    def test_tokens(self):
        self.assertEqual(self.rpc("ping", token="dfai_wrong").status_code, 401)
        self.assertEqual(self.client.get(reverse("ai_mcp"), HTTP_AUTHORIZATION=f"Bearer {self.token}").status_code, 405)
        _row, reader = AccessToken.issue(self.it, "Nur lesen", may_change=False)
        names = [t["name"] for t in self.rpc("tools/list", token=reader).json()["result"]["tools"]]
        self.assertIn("describe_database", names)
        self.assertNotIn("create_table", names)
        refused = self.rpc("tools/call", {"name": "create_table", "arguments": {"name": "X"}}, token=reader).json()["result"]
        self.assertTrue(refused["isError"])
        self.row.revoked_at = self.row.created_at
        self.row.save()
        self.assertEqual(self.rpc("ping").status_code, 401)
        self.assertNotIn(self.token, json.dumps(list(AccessToken.objects.values()), default=str), "only the hash is kept")

    def test_role_without_the_right(self):
        _row, token = AccessToken.issue(self.sek, "Sekretariat")
        self.assertEqual(self.rpc("ping", token=token).status_code, 403)

    def test_stdio(self):
        lines = "\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "describe_database", "arguments": {}}},
        ]) + "\nnot json\n"
        out = io.StringIO()
        mcp.serve_stdio(tools.Context(user=self.it), io.StringIO(lines), out)
        answers = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([a.get("id") for a in answers], [1, 2, None])
        self.assertEqual(answers[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertIn("tables", answers[1]["result"]["structuredContent"])
        self.assertEqual(answers[2]["error"]["code"], mcp.PARSE_ERROR)

    def test_management_command_context(self):
        from ai.management.commands.mcp import context_for
        from django.core.management.base import CommandError

        self.assertEqual(context_for(self.token).user, self.it)
        with self.assertRaises(CommandError):
            context_for("dfai_nope")


# ---------------------------------------------------------------- the assistant against stand-in servers

class StandIn:
    """A local HTTP server answering as a provider would, from a list of prepared answers; records requests."""

    def __init__(self, answers):
        self.answers, self.requests = list(answers), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}, "body": body})
                status, answer = outer.answers.pop(0) if outer.answers else (500, {"error": {"message": "no more answers"}})
                raw = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def anthropic_tool_use(name, args, call_id="toolu_1"):
    return 200, {"id": "msg_1", "type": "message", "role": "assistant", "stop_reason": "tool_use",
                 "content": [{"type": "text", "text": "Ich lege das an."}, {"type": "tool_use", "id": call_id, "name": name, "input": args}]}


def anthropic_text(text):
    return 200, {"id": "msg_2", "type": "message", "role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}


class AssistantTests(AiCase):
    def connect(self, server, provider=Connection.ANTHROPIC, key="sk-ant-test-1234567890"):
        connection = Connection(user=self.it, provider=provider, model="", base_url=server.url)
        providers.store_key(connection, key)
        connection.save()
        return connection

    def test_prepares_then_applies_with_anthropic(self):
        server = StandIn([anthropic_tool_use("create_tables_from_template", {"template": TEMPLATE, "apply": True}),
                          anthropic_text("Vorbereitet: Platten und Künstler. Bitte prüfen und anwenden.")])
        self.addCleanup(server.close)
        self.connect(server)
        self.login(self.it)
        answer = self.client.post(reverse("ai_assistant_send"), {"text": "Eine Datenbank für Schallplatten"}).json()
        self.assertFalse(answer["more"])
        self.assertIn("Bitte prüfen", answer["log"])
        self.assertIn("Anwenden", answer["pending"])
        self.assertFalse(Table.objects.exists(), "prepared, not saved")
        first = server.requests[0]
        self.assertEqual(first["path"], "/v1/messages")
        self.assertEqual(first["headers"]["x-api-key"], "sk-ant-test-1234567890")
        self.assertEqual(first["headers"]["anthropic-version"], providers.ANTHROPIC_VERSION)
        self.assertEqual(first["body"]["model"], "claude-opus-5-5")
        self.assertNotIn("dry_run", json.dumps(first["body"]["tools"]))
        self.assertNotIn("list_records", [t["name"] for t in first["body"]["tools"]])  # records are off
        result = server.requests[1]["body"]["messages"][-1]["content"][0]
        self.assertEqual((result["type"], result["tool_use_id"]), ("tool_result", "toolu_1"))
        self.assertIn('"prepared": true', result["content"])
        self.client.post(reverse("ai_assistant_apply"))
        self.assertTrue(Table.objects.filter(key="platten").exists())
        change = Change.objects.get()
        self.assertEqual(change.source, Change.ASSISTANT)
        conversation = Conversation.objects.get(user=self.it)
        self.assertEqual(conversation.pending, [])
        self.assertIn("applied", conversation.messages[-1]["content"])

    def test_later_steps_see_the_prepared_ones(self):
        server = StandIn([anthropic_tool_use("create_table", {"name": "Bücher"}, "t1"),
                          anthropic_tool_use("add_field", {"table": "buecher", "label": "Autor", "type": "text"}, "t2"),
                          anthropic_text("Fertig vorbereitet.")])
        self.addCleanup(server.close)
        self.connect(server)
        conversation = assistant.conversation_for(self.it)
        assistant.send(conversation, self.it, "Bücher mit Autor")
        self.assertEqual([s["tool"] for s in conversation.pending], ["create_table", "add_field"])
        self.assertFalse(Table.objects.exists())
        assistant.discard(conversation)
        self.assertEqual(conversation.pending, [])
        self.assertFalse(Table.objects.exists())

    def test_tool_errors_go_back_to_the_model(self):
        server = StandIn([anthropic_tool_use("add_field", {"table": "nirgends", "label": "X", "type": "text"}),
                          anthropic_text("Diese Tabelle gibt es nicht.")])
        self.addCleanup(server.close)
        self.connect(server)
        conversation = assistant.conversation_for(self.it)
        assistant.send(conversation, self.it, "Feld anlegen")
        result = server.requests[1]["body"]["messages"][-1]["content"][0]
        self.assertTrue(result["is_error"])
        self.assertEqual(conversation.pending, [])

    def test_rejected_key_is_said_plainly(self):
        server = StandIn([(401, {"type": "error", "error": {"type": "authentication_error", "message": "invalid x-api-key"}})])
        self.addCleanup(server.close)
        self.connect(server)
        conversation = assistant.conversation_for(self.it)
        assistant.send(conversation, self.it, "Hallo")
        self.assertEqual(conversation.log[-1]["role"], "error")
        self.assertIn("Schlüssel", conversation.log[-1]["text"])

    def test_local_model_in_openai_format(self):
        server = StandIn([
            (200, {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "describe_database", "arguments": "{}"}}]}}]}),
            (200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Die Datenbank ist noch leer."}}]}),
        ])
        self.addCleanup(server.close)
        self.connect(server, provider=Connection.LOCAL, key="")
        conversation = assistant.conversation_for(self.it)
        assistant.send(conversation, self.it, "Was gibt es?")
        self.assertEqual(server.requests[0]["path"], "/chat/completions")
        self.assertNotIn("authorization", server.requests[0]["headers"])
        self.assertEqual(server.requests[0]["body"]["messages"][0]["role"], "system")
        tool_message = server.requests[1]["body"]["messages"][-1]
        self.assertEqual((tool_message["role"], tool_message["tool_call_id"]), ("tool", "call_1"))
        self.assertEqual(conversation.log[-1]["text"], "Die Datenbank ist noch leer.")

    def test_needs_a_connection_and_ai_on(self):
        self.login(self.it)
        self.assertIn("Anbieter einrichten", self.client.get(reverse("ai_assistant")).content.decode())
        conversation = assistant.conversation_for(self.it)
        with self.assertRaises(assistant.AssistantError):
            assistant.send(conversation, self.it, "Hallo")
        switch(False)
        self.assertEqual(self.client.get(reverse("ai_assistant")).status_code, 404)


class SettingsPageTests(AiCase):
    def test_connection_key_is_encrypted_and_never_shown(self):
        self.login(self.it)
        self.client.post(reverse("ai_connection"), {"provider": "anthropic", "model": "", "key": "sk-ant-secret-abcdef123456", "action": "save"})
        connection = Connection.objects.get(user=self.it)
        self.assertNotIn("secret", connection.key)
        self.assertEqual(providers.key_of(connection), "sk-ant-secret-abcdef123456")
        page = self.client.get(reverse("ai_settings")).content.decode()
        self.assertNotIn("sk-ant-secret", page)
        self.assertIn("3456", page)
        response = self.client.post(reverse("ai_connection"), {"provider": "openai", "key": "", "action": "save"}, follow=True)
        self.assertIn("Schlüssel", response.content.decode())  # switching provider needs that provider's key
        self.client.post(reverse("ai_connection"), {"provider": "local", "base_url": "", "action": "save"})
        self.assertEqual(Connection.objects.get(user=self.it).base_url, providers.LOCAL_URL)
        self.client.post(reverse("ai_connection"), {"action": "remove"})
        self.assertFalse(Connection.objects.exists())

    def test_insecure_address_for_a_cloud_provider_is_refused(self):
        with self.assertRaises(providers.ProviderError):
            providers.clean_base_url("openai", "http://proxy.example")
        self.assertEqual(providers.clean_base_url("local", "http://192.168.1.5:1234/v1/"), "http://192.168.1.5:1234/v1")

    def test_token_shown_once(self):
        self.login(self.it)
        page = self.client.post(reverse("ai_token_new"), {"name": "Laptop", "may_change": "1"}).content.decode()
        row = AccessToken.objects.get(name="Laptop")
        self.assertIn(row.hint, page)
        self.assertIn("claude mcp add", page)
        self.assertNotIn("claude mcp add", self.client.get(reverse("ai_settings")).content.decode())
        self.client.post(reverse("ai_token_revoke", args=[row.pk]))
        self.assertIsNotNone(AccessToken.objects.get(pk=row.pk).revoked_at)

    def test_desktop_snippet_starts_the_running_app(self):
        import os
        import plistlib
        import sys
        import tempfile
        from pathlib import Path
        from unittest import mock

        from ai.views import _desktop_command

        with tempfile.TemporaryDirectory() as folder:
            bundle = Path(folder) / "DataFluss Test.app"
            (bundle / "Contents" / "MacOS").mkdir(parents=True)
            (bundle / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "schulverwaltung"}))
            sidecar = bundle / "Contents" / "Resources" / "sidecar" / "schule-sidecar"
            env = {"SCHULE_CLIENT_DB_NAME": "Musik", "SERVER_ID": "client-3e20c8dd63"}
            with mock.patch.dict(os.environ, env), mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(sys, "executable", str(sidecar)):
                self.assertEqual(_desktop_command(), {"command": str(bundle / "Contents" / "MacOS" / "schulverwaltung"), "database": "3e20c8dd63"})
                self.login(self.it)
                page = self.client.post(reverse("ai_token_new"), {"name": "Mac"}).content.decode()
            self.assertIn('MacOS/schulverwaltung", "args": ["--mcp", "3e20c8dd63"]', page)
        self.assertEqual(_desktop_command()["command"], "/Applications/DataFluss.app/Contents/MacOS/schulverwaltung")

    @override_settings()
    def test_connected_computer_cannot_switch(self):
        import os
        from unittest import mock

        self.login(self.it)
        with mock.patch.dict(os.environ, {"SYNC_TOKEN": "x"}):
            self.client.post(reverse("ai_switch"), {})
        self.assertTrue(SchoolSettings.load().ai_enabled)
