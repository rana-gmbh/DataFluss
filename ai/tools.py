"""The tools AI may use on a database (docs/AI-PLAN.md §4), shared by the MCP server (ai/mcp.py) and the
assistant (ai/assistant.py), so what AI may do is decided in one place.

Every tool calls the same services as the designer and the record pages (tables/services.py, links.py,
blueprints.py), so every check of theirs applies. A tool's kind decides what else it needs:

    read        AI on for the database, the right "KI nutzen"
    design      also "Tabellen gestalten"; a changing call
    rows_read   also the switch "KI darf Datensätze lesen und ändern" and the table's read right
    rows_write  as rows_read with the edit right; a changing call
    history     the person's own AI changes; undoing one is a changing call

A changing call runs in one transaction. With dry_run it is rolled back and only says what would happen;
otherwise what it did is noted (ai/recorder.py) as one ai.Change that can be undone.

Descriptions and results are written for models, in English; messages from the services stay in the person's
language, so the model can pass them on.
"""
import json
import uuid
from dataclasses import dataclass, field as dataclass_field
from datetime import date, datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from core import audit, fieldtypes as ft
from core.models import SchoolSettings, SavedView

from .models import Change
from . import recorder

READ, DESIGN, ROWS_READ, ROWS_WRITE, HISTORY = "read", "design", "rows_read", "rows_write", "history"
CHANGING = {DESIGN, ROWS_WRITE}
MAX_RECORDS = 100  # records per call (list, create, update, delete)


class ToolError(Exception):
    """A problem the model should read and react to: the message says what is wrong in plain words."""


class Denied(ToolError):
    """The person (or the token) may not use this tool here."""


@dataclass
class Context:
    user: object
    source: str = Change.MCP  # Change.MCP or Change.ASSISTANT
    may_change: bool = True  # an MCP token "read only" sets this to False
    request: object = None
    notes: list = dataclass_field(default_factory=list)


@dataclass
class Tool:
    name: str
    kind: str
    description: str
    properties: dict
    required: tuple
    handler: object
    changing: bool = False  # history tools: undo changes, list does not

    def schema(self):
        props = dict(self.properties)
        if self.changing:
            props["dry_run"] = {"type": "boolean", "description": "Only check and report what would happen; nothing is saved."}
        return {"type": "object", "properties": props, "required": list(self.required), "additionalProperties": False}


TOOLS = {}


def tool(name, kind, description, properties=None, required=(), changing=None):
    def register(handler):
        TOOLS[name] = Tool(name, kind, description.strip(), properties or {}, tuple(required), handler,
                           kind in CHANGING if changing is None else changing)
        return handler
    return register


# ---------------------------------------------------------------- switches and rights

def enabled():
    return SchoolSettings.load().ai_enabled


def rows_allowed():
    return SchoolSettings.load().ai_rows


def may_use(user):
    return bool(user and user.is_authenticated and user.is_active and enabled() and user.can("ai.use"))


def _allowed(ctx, item, school):
    """None when the tool may be used, else why not."""
    if not school.ai_enabled:
        return _("KI ist für diese Datenbank ausgeschaltet.")
    if not ctx.user.can("ai.use"):
        return _("Ihre Rolle darf KI nicht nutzen.")
    if item.kind == DESIGN and not ctx.user.can("tables.design"):
        return _("Ihre Rolle darf keine Tabellen gestalten.")
    if item.kind in (ROWS_READ, ROWS_WRITE) and not school.ai_rows:
        return _("KI darf in dieser Datenbank keine Datensätze lesen oder ändern (Einstellungen → KI).")
    if item.changing and not ctx.may_change:
        return _("Dieser Zugang darf nur lesen.")
    return None


def available(ctx):
    """The tools this person (and token) may use now."""
    school = SchoolSettings.load()
    return [t for t in TOOLS.values() if _allowed(ctx, t, school) is None]


# ---------------------------------------------------------------- calling

class _Rollback(Exception):
    def __init__(self, result):
        self.result = result


def call(ctx, name, args, record_change=True):
    """Runs a tool and returns its result (a dict for the model). Raises ToolError."""
    item = TOOLS.get(name)
    if item is None:
        raise ToolError(f"Unknown tool: {name}")
    if (why := _allowed(ctx, item, SchoolSettings.load())) is not None:
        raise Denied(why)
    args = dict(args or {})
    dry_run = bool(args.pop("dry_run", False)) if item.changing else False
    unknown = set(args) - set(item.properties)
    if unknown:
        raise ToolError(f"Unknown arguments: {', '.join(sorted(unknown))}")
    missing = [key for key in item.required if args.get(key) in (None, "", [])]
    if missing:
        raise ToolError(f"Missing arguments: {', '.join(missing)}")
    if not item.changing:
        return _guarded(item, ctx, args)
    if item.kind == HISTORY:  # undoing notes and logs itself (ai/recorder.py)
        with transaction.atomic():
            if not dry_run:
                return _guarded(item, ctx, args)
            try:
                with transaction.atomic():
                    raise _Rollback(_guarded(item, ctx, args))
            except _Rollback as done:
                return {**done.result, "dry_run": True, "saved": False}
    if dry_run:
        try:
            with transaction.atomic():
                result = _guarded(item, ctx, args)
                raise _Rollback(result)
        except _Rollback as done:
            return {**done.result, "dry_run": True, "saved": False}
    with recorder.recording() as entries:
        with transaction.atomic():
            result = _guarded(item, ctx, args)
    summary = str(result.get("summary") or name)[:300]
    if record_change and entries:
        change = Change.objects.create(user=ctx.user, source=ctx.source, tool=name, summary=summary, entries=entries)
        result["change_id"] = str(change.pk)
    audit.log("ai", f"KI ({'MCP' if ctx.source == Change.MCP else 'Assistent'}): {summary}"[:300], request=ctx.request,
              user=ctx.user if ctx.request is None else None)
    return result


def _guarded(item, ctx, args):
    from tables.blueprints import BlueprintError

    try:
        return item.handler(ctx, **args)
    except ValidationError as exc:
        raise ToolError(" ".join(exc.messages))
    except BlueprintError as exc:
        raise ToolError(str(exc))
    except TypeError as exc:
        raise ToolError(f"Wrong arguments: {exc}")


# ---------------------------------------------------------------- helpers

def _plain(value):
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def _table(ctx, ref, for_rows=None):
    """A table by key or by name, readable by the person (editable for for_rows="edit")."""
    from tables import services
    from tables.models import Table

    ref = str(ref or "").strip()
    table = Table.objects.filter(key=ref).first() or next(
        (t for t in Table.objects.all() if ref.casefold() in (t.name.casefold(), t.display_name.casefold())), None)
    if table is None or not services.may_read(ctx.user, table):
        raise ToolError(f"Unknown table: {ref}. Call describe_database for the tables and their keys.")
    if for_rows == "edit" and not services.may_edit(ctx.user, table):
        raise Denied(_("Sie dürfen in %(table)s nichts ändern.") % {"table": table.display_name})
    return table


def _field(table, ref, include_archived=True, user=None):
    from tables import services

    ref = str(ref or "").strip()
    fields = services.fields_of(table, include_archived=include_archived, user=user)
    found = next((f for f in fields if f.key == ref), None) or next(
        (f for f in fields if ref.casefold() in (f.label.casefold(), f.display_label.casefold())), None)
    if found is None:
        raise ToolError(f"Unknown field {ref} in table {table.key}. Call get_table for its fields.")
    return found


def _field_info(field):
    info = {"key": field.key, "label": field.display_label, "type": field.type}
    if field.options:
        info["options"] = [o["value"] for o in field.options]
    if field.config:
        info["config"] = field.config
    for flag in ("required", "unique"):
        if getattr(field, flag):
            info[flag] = True
    if not field.in_grid:
        info["in_list"] = False
    if field.help_text:
        info["help"] = field.help_text
    if field.archived:
        info["archived"] = True
    return info


def _options(raw):
    """Options as the model gives them: ["Rot", "Blau"] or [{"value": "Rot", "color": "#ff0000"}]."""
    out = []
    for item in raw or []:
        if isinstance(item, dict):
            value = str(item.get("value") or "").strip()[:100]
            color = str(item.get("color") or "")
        else:
            value, color = str(item).strip()[:100], ""
        if value and value not in [o["value"] for o in out]:
            from tables.template_check import COLOR

            out.append({"value": value, "color": color if COLOR.match(color) else ""})
    return out


def _config_for(table, type_, config):
    """The settings of a new field from what the model wrote (as the field dialog would send them)."""
    from tables import links, services

    config = dict(config or {})
    if type_ == "link":
        target = str(config.get("target") or config.get("table") or "").strip()
        if target and not target.startswith("table:") and target not in links.BUILT_IN:
            target = f"table:{_table_key(target)}"
        return links.clean_config("link", {"target": target, "multiple": config.get("multiple"), "reverse": config.get("reverse") or ""})
    if type_ in ("file", "image"):
        return links.clean_config(type_, {"multiple": config.get("multiple")})
    if type_ == "formula":
        return services.formula_config(table, {"expression": config.get("expression") or "", "decimals": config.get("decimals")})
    if type_ == "number":
        return services.clean_config("number", {k: "" if config.get(k) is None else str(config.get(k)) for k in ("decimals", "unit", "min", "max")})
    if type_ == "rating":
        return services.rating_config({"max": config.get("max") or 5, "half": config.get("half", True)})
    if type_ == "textarea":
        return {"format": "markdown"} if config.get("format") == "markdown" else {}
    return {}


def _table_key(ref):
    from tables.models import Table

    table = Table.objects.filter(key=ref).first() or next((t for t in Table.objects.all() if ref.casefold() in (t.name.casefold(), t.display_name.casefold())), None)
    return table.key if table else ref


def _refresh_titles(table):
    from tables import services
    from tables.models import Record

    fields = services.fields_of(table)
    for record in Record.everything.filter(table=table):
        before = (record.title, record.search_text)
        services.refresh(record, fields)
        if (record.title, record.search_text) != before:
            record.save()


def _record_out(record, fields, user):
    from tables import formula, links, services

    values = {}
    for field in fields:
        if services.holds_value(field):
            if field.type == "secret":
                if services.stored(record, field):
                    values[field.key] = ft.MASKED
                continue
            raw = services.value(record, field)
            if raw not in (None, "", []):
                values[field.key] = _plain(raw)
        elif field.type == "link":
            shown = links.shown_targets(record, field, user)
            shown = [{"id": t["id"], "title": str(t["title"])} for t in shown if t.get("visible")]
            if shown:
                values[field.key] = shown
        elif field.type == "formula":
            text, problem = formula.display(record, field, formula.Context(user))  # the user's rights limit what it reads
            if text and not problem:
                values[field.key] = text
        elif field.type in ("file", "image"):
            names = [a.name for a in links.files(record, field)]
            if names:
                values[field.key] = names
    return {"id": str(record.pk), "title": record.title, "values": values}


# ---------------------------------------------------------------- reading the structure

@tool("describe_database", READ, """
Overview of this DataFluss database: its tables (key, name, section, number of records) with their fields
(key, label, type), the field types a new field may have, and whether records may be read and changed through
AI here. Start here before changing anything.""")
def describe_database(ctx):
    from core import modules
    from django.db.models import Count
    from tables import services
    from tables.models import Record

    counts = {row["table_id"]: row["n"] for row in Record.objects.values("table_id").order_by().annotate(n=Count("id"))}
    tables = []
    for table in services.readable(ctx.user, include_archived=True):
        fields = services.fields_of(table, user=ctx.user)
        item = {"key": table.key, "name": table.display_name, "records": counts.get(table.pk, 0),
                "fields": [{"key": f.key, "label": f.display_label, "type": f.type} for f in fields]}
        for name, value in (("section", table.section), ("description", table.description)):
            if value:
                item[name] = value
        if table.archived:
            item["archived"] = True
        tables.append(item)
    school = SchoolSettings.load()
    return {
        "database": school.name, "tables": tables, "modules": sorted(modules.active()),
        "field_types": {key: str(label) for key, label in services.CREATE_TYPES},
        "records_access": school.ai_rows, "may_design": ctx.user.can("tables.design"),
        "hint": "get_table gives a table's details; guide explains field types, formulas, record pages and the template "
                "format; create_tables_from_template builds several linked tables in one step.",
    }


@tool("get_table", READ, """
Details of one table: every field with its key, type, options and settings, which field names a record,
the rights of each role, its record page (mask) and its saved views.""",
      {"table": {"type": "string", "description": "Key or name of the table"}}, ("table",))
def get_table(ctx, table):
    from masks.models import Mask
    from tables import services
    from tables.models import Record

    table = _table(ctx, table)
    fields = services.fields_of(table, include_archived=True, user=ctx.user)
    mask = Mask.objects.filter(table=table, is_default=True).first()
    version = mask.published if mask else None
    return {
        "key": table.key, "name": table.display_name, "description": table.description, "section": table.section, "icon": table.icon,
        "archived": table.archived, "in_sidebar": table.in_nav, "title_field": services.title_field(table, [f for f in fields if not f.archived]).key
        if services.title_field(table, [f for f in fields if not f.archived]) else "",
        "fields": [_field_info(f) for f in fields], "rights": table.rights or {}, "roles": dict((k, str(v)) for k, v in services.roles()),
        "look": table.look or {}, "record_page": version.tree if version else None,
        "views": [{"name": v.name, "config": v.config} for v in SavedView.objects.filter(entity=f"table:{table.key}", owner=None)],
        "records": Record.objects.filter(table=table).count(),
        "from_template": (table.template or {}).get("id"),
    }


@tool("export_tables", READ, """
The design of tables as one DataFluss template (JSON): fields, record pages, printouts and shared views.
The same format create_tables_from_template takes, so it is a good example to follow. Sample records
are only included with records=true and when records may be read through AI.""",
      {"tables": {"type": "array", "items": {"type": "string"}, "description": "Keys of the tables; empty: all readable tables"},
       "records": {"type": "boolean", "description": "Include up to 20 records per table as sample records"}})
def export_tables(ctx, tables=None, records=False):
    from tables import blueprints, services

    chosen = [_table(ctx, ref) for ref in tables] if tables else services.readable(ctx.user)
    if not chosen:
        return {"template": None, "note": "There are no tables yet."}
    with_rows = bool(records) and rows_allowed()
    data, _problems, skipped = blueprints.export(chosen, {"id": "export", "title": SchoolSettings.load().name[:100]}, demo=with_rows, user=ctx.user)
    return {"template": data, "left_out": skipped, "records_included": with_rows}


GUIDES = {
    "field_types": """Field types of own tables (the "type" of a field):
text, textarea (config {"format": "markdown"} for formatted text), number (config: decimals 0-6, unit, min, max),
rating (stars; config: max 3-10, half true/false), bool (yes/no), choice and multichoice (need "options", a list of
values), date (ISO 2026-11-29), datetime, email, phone, url, secret (encrypted; never shown to AI), link (a link to
records of another table; config {"target": "<table key>", "multiple": true|false, "reverse": "<label of the field
shown on the other side>"}; or target "pupil", "staff", "asset" where Schulverwaltung is used), file and image
(uploads; config {"multiple": true}), formula (computed; config {"expression": "...", "decimals": n}).
Keys: a table key is 1-20 characters a-z, 0-9, _; a field key starts with f_. Keys never change; labels may.""",
    "formulas": """Formulas (field type "formula") compute a value when it is read. References name fields in curly braces,
by label or key: {Preis} * {Menge}; text joins with &: {Vorname} & " " & {Nachname}.
Links: count({Ausleihen}) counts linked records, sum({Positionen}.{Betrag}) adds a field of linked records,
{@ausleihen.f_buch} are the records of table ausleihen whose link field f_buch points here.
Functions: if(cond, a, b), isempty, coalesce, round(x, n), floor, ceil, abs, min, max, len, upper, lower, trim,
concat, contains, today(), now(), year, month, day, days(from, to), age(birthday), format, count, sum, avg, first, join.
Comparisons = != < > <= >=, logic and/or/not, null, true, false. In a template, write the stored form with keys:
{f_preis} * {f_menge}, sum({f_positionen}.{f_betrag}). check_formula tests a formula before a field is made.""",
    "record_pages": """A record page (mask) is a tree: {"tabs": [{"id": "t1", "title": "Allgemein", "sections": [{"id": "s1",
"title": "", "items": [{"type": "field", "field": "f_titel", "w": 6}, {"type": "field", "field": "f_notiz", "w": 12},
{"type": "text", "text": "A hint", "w": 12}, {"type": "block", "block": "history", "w": 12}]}]}]}.
w is the width in a 12-column grid (3, 4, 6, 8, 12). An item may show only when a field has a value:
"show_if": {"field": "f_status", "value": "Ausgeliehen"}. Ids are short tokens (letters, digits, _ and -).""",
    "views": """A saved view of a table's list: {"columns": ["f_titel", "f_jahr"], "sort": [{"column": "f_jahr", "dir": "desc"}],
"filters": {"f_status": ["Offen", "Neu"]}, "layout": "list" or "gallery"}. Filters list the values a field may have.
Use the field keys of get_table.""",
    "templates": """A template builds several tables at once with create_tables_from_template. Format:
{"title": "Schallplatten", "tables": [
  {"key": "platten", "name": "Platten", "icon": "star", "section": "Musik", "title_field": "f_titel",
   "rights": {"team": "edit", "gast": "read"},
   "fields": [{"key": "f_titel", "label": "Titel", "type": "text", "required": true},
              {"key": "f_jahr", "label": "Jahr", "type": "number"},
              {"key": "f_genre", "label": "Genre", "type": "choice", "options": [{"value": "Jazz"}, {"value": "Rock"}]},
              {"key": "f_kuenstler", "label": "Künstler", "type": "link", "config": {"target": "record", "table": "kuenstler"}},
              {"key": "f_alter", "label": "Alter", "type": "formula", "config": {"expression": "year(today()) - {f_jahr}"}}]},
  {"key": "kuenstler", "name": "Künstler", "icon": "users", "fields": [{"key": "f_name", "label": "Name", "type": "text"}]}],
 "masks": [{"table": "platten", "name": "Platte", "tree": {"tabs": [...]}}],
 "views": [{"table": "platten", "name": "Neueste", "config": {"sort": [{"column": "f_jahr", "dir": "desc"}]}}],
 "demo": {"kuenstler": [{"f_name": "Miles Davis"}], "platten": [{"f_titel": "Kind of Blue", "f_jahr": 1959, "f_kuenstler": "Miles Davis"}]}}
Rules: table keys must not exist yet; link fields name their table with {"target": "record", "table": "<key>"};
demo rows link by the title of the target record; roles in rights are team, gast, sekretariat, schulleitung (IT always
edits); no URLs in texts. Icons: table, book, list, calendar, users, tag, archive, laptop, clipboard, heart, school,
file, image, key, wrench, film, tv, clapper, popcorn, star, bookmark, notebook, globe.
Call it first without apply to check it, then with apply=true.""",
}


@tool("guide", READ, """
Explains how DataFluss works where models need exact formats: field_types, formulas, record_pages, views, templates.""",
      {"topic": {"type": "string", "enum": sorted(GUIDES), "description": "What to explain"}}, ("topic",))
def guide(ctx, topic):
    if topic not in GUIDES:
        raise ToolError(f"Unknown topic. Topics: {', '.join(sorted(GUIDES))}")
    return {"topic": topic, "text": GUIDES[topic]}


@tool("check_formula", READ, """
Checks a formula for a table without saving anything: its stored form, its result type and, when records may be
read through AI, its value for the first records.""",
      {"table": {"type": "string"}, "expression": {"type": "string", "description": "The formula, with field labels or keys in braces"}},
      ("table", "expression"))
def check_formula(ctx, table, expression):
    from tables import formula, services

    table = _table(ctx, table)
    config = services.formula_config(table, {"expression": expression})
    out = {"ok": True, "stored": config["expression"], "result": config["result"]}
    if rows_allowed():
        out["examples"] = [{"record": title, "value": text, "problem": problem} for title, text, problem in formula.preview(table, config["expression"], user=ctx.user)]
    return out


# ---------------------------------------------------------------- changing the design

@tool("create_tables_from_template", DESIGN, """
Builds several tables at once from a template (see guide topic "templates"): tables, fields, links between
them, formulas, record pages, saved views and sample records, all in one transaction. Without apply=true it
only checks the template with the same strict check as templates shared on datafluss.de and says what it would
create. Use this to set up a new database or a group of related tables.""",
      {"template": {"type": "object", "description": "The template: title, tables, and optionally masks, views, demo"},
       "apply": {"type": "boolean", "description": "true builds it; false (default) only checks it"}}, ("template",), changing=True)
def create_tables_from_template(ctx, template, apply=False):
    from tables import blueprints, template_check as tc
    from tables.models import Table

    if not isinstance(template, dict):
        raise ToolError("The template must be a JSON object.")
    data = json.loads(json.dumps(template))
    data.setdefault("format", tc.FORMAT)
    data["id"] = f"ai_{uuid.uuid4().hex[:12]}"
    data["version"] = 1
    data.setdefault("title", (data.get("tables") or [{}])[0].get("name", "KI") if isinstance(data.get("tables"), list) else "KI")
    data["requires"] = []
    data.pop("database", None)
    problems = tc.check_untrusted(data)
    taken = [t.get("key") for t in data.get("tables") or [] if isinstance(t, dict) and Table.objects.filter(key=t.get("key")).exists()]
    if taken:
        problems.append(f"These table keys exist already: {', '.join(map(str, taken))}. Choose other keys or change the existing tables.")
    summary = tc.summary(data) if not problems else None
    if problems or not apply:
        return {"ok": not problems, "problems": problems, "would_create": summary, "saved": False,
                "summary": _("Vorlage geprüft") if not problems else _("Vorlage mit Problemen")}
    report = blueprints.apply(data, ctx.user, demo=bool(data.get("demo")), request=ctx.request)
    for spec in data["tables"]:  # tables made by AI are the database's own, not a template's to update later
        table = Table.objects.get(key=spec["key"])
        table.template = None
        table.save()
    names = ", ".join(t["name"] for t in summary["tables"])
    return {"ok": True, "created": report["created"], "tables": [t["key"] for t in data["tables"]],
            "summary": _("Tabellen angelegt: %(names)s") % {"names": names}}


@tool("create_table", DESIGN, """
Creates one table. It starts with a text field "Name" (key f_name) that names its records; more fields can be given
here or added with add_field. access: "it" (only IT, default), "read" (all roles read) or "edit" (all roles edit).""",
      {"name": {"type": "string"}, "description": {"type": "string"}, "section": {"type": "string", "description": "Sidebar section"},
       "icon": {"type": "string"}, "access": {"type": "string", "enum": ["it", "read", "edit"]},
       "fields": {"type": "array", "items": {"type": "object"}, "description": "Fields to add, each as add_field takes them (label, type, options, config, required, help)"}},
      ("name",))
def create_table(ctx, name, description="", section="", icon="", access="it", fields=None):
    from tables import services
    from tables.views import ICONS

    table = services.create_table(name, request=ctx.request)
    services.set_access(table, access, request=ctx.request)
    table.description = (description or "").strip()[:300]
    table.section = " ".join((section or "").split())[:60]
    if icon in ICONS:
        table.icon = icon
    table.save()
    made = []
    for spec in fields or []:
        if not isinstance(spec, dict):
            raise ToolError("Each field must be an object with label and type.")
        made.append(_add_field(ctx, table, **{k: v for k, v in spec.items() if k in ("label", "type", "options", "config", "required", "help", "in_list")})["field"])
    return {"table": table.key, "name": table.display_name, "fields": [_field_info(f) for f in services.fields_of(table)],
            "summary": _("Tabelle angelegt: %(name)s") % {"name": table.name}}


@tool("update_table", DESIGN, """
Changes a table's name, description, icon, sidebar section, the field that names its records (title_field), whether
it shows in the sidebar, or archives/restores it (archived tables keep their records but cannot be changed).""",
      {"table": {"type": "string"}, "name": {"type": "string"}, "description": {"type": "string"}, "icon": {"type": "string"},
       "section": {"type": "string"}, "title_field": {"type": "string"}, "in_sidebar": {"type": "boolean"}, "archived": {"type": "boolean"}},
      ("table",))
def update_table(ctx, table, name=None, description=None, icon=None, section=None, title_field=None, in_sidebar=None, archived=None):
    from masks import i18n
    from tables import services
    from tables.views import ICONS

    table = _table(ctx, table)
    if table.archived and archived is not False:
        raise ToolError("The table is archived. Restore it first (archived=false).")
    if name:
        table.name, table.names = i18n.rename(table.name, table.names, str(name)[:100], "all")
    if description is not None:
        table.description = str(description).strip()[:300]
    if icon is not None:
        if icon not in ICONS:
            raise ToolError(f"Unknown icon. Icons: {', '.join(ICONS)}")
        table.icon = icon
    if section is not None:
        table.section = " ".join(str(section).split())[:60]
    if in_sidebar is not None:
        table.in_nav = bool(in_sidebar)
    titles = False
    if title_field is not None:
        named = _field(table, title_field, include_archived=False)
        if not services.may_name(named):
            raise ToolError("This field cannot name records (text, number, date, choice, e-mail, phone, url or a formula of own fields).")
        titles = named.key != table.title_field
        table.title_field = named.key
    if archived is not None:
        table.archived = bool(archived)
    table.save()
    if titles:
        _refresh_titles(table)
    return {"table": table.key, "summary": _("Tabelle %(name)s geändert") % {"name": table.name}}


def _add_field(ctx, table, label, type, options=None, config=None, required=False, help="", in_list=True):
    from tables import links, services

    if type not in dict(services.CREATE_TYPES):
        raise ToolError(f"Unknown field type {type}. Types: {', '.join(k for k, _l in services.CREATE_TYPES)}")
    clean = _config_for(table, type, config)
    opts = _options(options)
    field = services.create_field(table, label, type, "\n".join(o["value"] for o in opts), required=bool(required), help_text=help or "",
                                  in_grid=in_list is not False, config=clean, request=ctx.request)
    if opts and any(o["color"] for o in opts):
        field.options = opts
        field.save()
    other = None
    if type == "link" and clean.get("reverse"):
        other = links.make_backlink(field, clean["reverse"], request=ctx.request)
    return {"field": field, "backlink": other}


@tool("add_field", DESIGN, """
Adds a field to a table. See guide topic field_types for types and their config. Choice fields need options.
A link field points to another table: config {"target": "<table key>", "multiple": true, "reverse": "<label on the other side>"}.""",
      {"table": {"type": "string"}, "label": {"type": "string"}, "type": {"type": "string"},
       "options": {"type": "array", "items": {}, "description": "Values of a choice or multichoice field, strings or {value, color}"},
       "config": {"type": "object"}, "required": {"type": "boolean"}, "help": {"type": "string"},
       "in_list": {"type": "boolean", "description": "Shown as a column in the list (default true)"}},
      ("table", "label", "type"))
def add_field(ctx, table, label, type, options=None, config=None, required=False, help="", in_list=True):
    table = _table(ctx, table)
    if table.archived:
        raise ToolError("The table is archived.")
    made = _add_field(ctx, table, label, type, options, config, required, help, in_list)
    out = {"table": table.key, "field": _field_info(made["field"]),
           "summary": _("Feld %(field)s in %(table)s angelegt") % {"field": made["field"].label, "table": table.name}}
    if made["backlink"] is not None:
        out["backlink"] = {"table": made["backlink"].table.key, "field": made["backlink"].key}
    return out


@tool("update_field", DESIGN, """
Changes a field: label, help, required, unique, shown in the list, its options (the full new list; values in use
cannot be removed), its config (number, rating, textarea, formula, multiple of links and files), or its type to a
compatible one (text ↔ textarea/email/phone/url/choice/number/date, choice → multichoice, number ↔ rating).""",
      {"table": {"type": "string"}, "field": {"type": "string", "description": "Key or label"}, "label": {"type": "string"},
       "help": {"type": "string"}, "required": {"type": "boolean"}, "unique": {"type": "boolean"}, "in_list": {"type": "boolean"},
       "options": {"type": "array", "items": {}}, "config": {"type": "object"}, "type": {"type": "string"}},
      ("table", "field"))
def update_field(ctx, table, field, label=None, help=None, required=None, unique=None, in_list=None, options=None, config=None, type=None):
    from masks import i18n
    from tables import services
    from tables.models import Record

    table = _table(ctx, table)
    item = _field(table, field, include_archived=False)
    if type and type != item.type:
        services.change_type(item, type, request=ctx.request)
        item.refresh_from_db()
    if label:
        item.label, item.labels = i18n.rename(item.label, item.labels, str(label)[:100], "all")
    if help is not None:
        item.help_text = str(help).strip()[:200]
    if required is not None:
        item.required = bool(required)
    if unique is not None:
        item.unique = bool(unique) and services.holds_value(item) and item.type not in ("bool", "secret", "multichoice", "textarea", "rating")
    if in_list is not None:
        item.in_grid = bool(in_list)
    if options is not None:
        if not ft.TYPES[item.type].options:
            raise ToolError("Only choice and multichoice fields have options.")
        new = _options(options)
        if not new:
            raise ToolError("A choice field needs at least one option.")
        kept = {o["value"]: o for o in item.options}
        gone = set(kept) - {o["value"] for o in new}
        stored = [(r.values or {}).get(item.key) for r in Record.everything.filter(table=table).only("values")]
        used = sorted(v for v in gone if any(v == x or (isinstance(x, list) and v in x) for x in stored))
        if used:
            raise ToolError(f"These options are still used by records and cannot be removed: {', '.join(used)}")
        item.options = [{**kept.get(o["value"], {}), **o, "color": o["color"] or kept.get(o["value"], {}).get("color", "")} for o in new]
    if config is not None:
        if item.type in ("number", "rating", "textarea", "formula"):
            item.config = _config_for(table, item.type, config)
        elif item.type in ("link", "file", "image"):
            item.config = services._changed_link_config(item, {"multiple": config.get("multiple", (item.config or {}).get("multiple")),
                                                              "reverse": config.get("reverse", (item.config or {}).get("reverse", ""))})
    item.save()
    _refresh_titles(table)
    return {"table": table.key, "field": _field_info(item), "summary": _("Feld %(field)s in %(table)s geändert") % {"field": item.label, "table": table.name}}


@tool("archive_field", DESIGN, """
Archives a field (its values are kept but it is no longer shown or changed), or restores it with archived=false.""",
      {"table": {"type": "string"}, "field": {"type": "string"}, "archived": {"type": "boolean"}}, ("table", "field"))
def archive_field(ctx, table, field, archived=True):
    table = _table(ctx, table)
    item = _field(table, field)
    if archived and services_title_key(table) == item.key:
        raise ToolError("This field names the records. Choose another title_field first (update_table).")
    item.archived = bool(archived)
    item.save()
    _refresh_titles(table)
    word = _("archiviert") if archived else _("wiederhergestellt")
    return {"table": table.key, "field": item.key, "archived": item.archived,
            "summary": _("Feld %(field)s in %(table)s %(what)s") % {"field": item.label, "table": table.name, "what": word}}


def services_title_key(table):
    from tables import services

    named = services.title_field(table, services.fields_of(table))
    return named.key if named else ""


@tool("order_fields", DESIGN, """
Sets the order of a table's fields (in lists and the automatic record page): the field keys in their new order.""",
      {"table": {"type": "string"}, "fields": {"type": "array", "items": {"type": "string"}}}, ("table", "fields"))
def order_fields(ctx, table, fields):
    from tables import services

    table = _table(ctx, table)
    keys = [_field(table, ref).key for ref in fields]
    services.set_order(table, keys)
    return {"table": table.key, "order": [f.key for f in services.fields_of(table)], "summary": _("Reihenfolge der Felder in %(table)s geändert") % {"table": table.name}}


@tool("set_table_rights", DESIGN, """
Sets which role may read or edit a table's records: {"<role>": "none" | "read" | "edit"}. Roles not named get "none";
IT always edits. get_table lists the roles.""",
      {"table": {"type": "string"}, "rights": {"type": "object"}}, ("table", "rights"))
def set_table_rights(ctx, table, rights):
    from tables import services

    table = _table(ctx, table)
    roles = dict(services.roles())
    unknown = set(rights) - set(roles)
    if unknown:
        raise ToolError(f"Unknown roles: {', '.join(sorted(unknown))}. Roles: {', '.join(roles)}")
    services.set_rights(table, {k: v for k, v in rights.items()}, request=ctx.request)
    return {"table": table.key, "rights": table.rights, "summary": _("Rechte der Tabelle %(table)s geändert") % {"table": table.name}}


def _strict(table, extra):
    """Problems of a mask or view, by the strict template check on a template of just this table."""
    from tables import blueprints, template_check as tc

    data, _problems, _skipped = blueprints.export([table], {"id": "probe", "title": "Probe"})
    data.pop("masks", None), data.pop("views", None), data.pop("prints", None)
    data.update(extra)
    return tc.check_untrusted(data, reserved=set())


@tool("set_record_page", DESIGN, """
Replaces the record page (mask) of a table: tabs, sections and items in a 12-column grid. See guide topic record_pages.
The page is published at once; the previous version stays in the mask's history.""",
      {"table": {"type": "string"}, "tree": {"type": "object"}}, ("table", "tree"))
def set_record_page(ctx, table, tree):
    from masks import services as ms
    from masks.views import _blocks_of, _clean_tree
    from tables import masks as table_masks

    table = _table(ctx, table)
    if problems := _strict(table, {"masks": [{"table": table.key, "name": table.name[:80], "tree": tree}]}):
        raise ToolError(" ".join(problems))
    from masks.models import MaskVersion

    mask = table_masks.ensure_mask(table, ctx.user)
    clean = _clean_tree(tree, _blocks_of(mask))
    if not clean["tabs"]:
        raise ToolError("A record page needs at least one tab.")
    for old in mask.versions.filter(status=MaskVersion.DRAFT):  # one by one, so undo can bring them back
        old.delete()
    for old in mask.versions.filter(status=MaskVersion.PUBLISHED):
        old.status = MaskVersion.RETIRED
        old.save()
    version = ms.publish_tree(mask, clean, ctx.user)
    return {"table": table.key, "version": version.number, "summary": _("Datensatzseite von %(table)s geändert") % {"table": table.name}}


@tool("save_view", DESIGN, """
Saves a shared view of a table's list (columns, sort, filters, list or gallery), or replaces the shared view of
that name. See guide topic views.""",
      {"table": {"type": "string"}, "name": {"type": "string"}, "config": {"type": "object"}}, ("table", "name", "config"))
def save_view(ctx, table, name, config):
    table = _table(ctx, table)
    name = str(name).strip()[:80]
    if problems := _strict(table, {"views": [{"table": table.key, "name": name, "config": config}]}):
        raise ToolError(" ".join(problems))
    view = SavedView.objects.filter(entity=f"table:{table.key}", owner=None, name=name).first() or SavedView(entity=f"table:{table.key}", owner=None, name=name)
    view.config = config
    view.save()
    return {"table": table.key, "view": name, "summary": _("Ansicht %(view)s für %(table)s gespeichert") % {"view": name, "table": table.name}}


# ---------------------------------------------------------------- records

def _values_by_key(table, values, user):
    """{field key: raw} from what the model wrote, by key or label; refuses fields it may not set."""
    from core import fieldrules
    from tables import services

    out = {}
    for ref, raw in (values or {}).items():
        field = _field(table, ref, include_archived=False, user=user)
        if field.type in ("formula", "backlink", "file", "image"):
            raise ToolError(f"{field.key} ({field.type}) cannot be set here.")
        if not services.holds_value(field) and field.type != "link":
            raise ToolError(f"{field.key} cannot be set here.")
        if user is not None and not fieldrules.may_change(user, fieldrules.table_entity(table), field.key):
            raise ToolError(f"{field.key} may only be read by this role.")
        out[field] = raw
    return out


def _raw(field, raw):
    if field.type == "bool":
        return "1" if raw in (True, 1, "1", "true", "ja", "yes") else ""
    if isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool):
        return str(raw)
    return raw


def _link_ids(field, raw):
    """Link targets as ids or as titles of records of the target table."""
    from tables import links
    from tables.models import Record

    items = raw if isinstance(raw, list) else ([] if raw in (None, "") else [raw])
    ids = []
    target = links.target_table(field)
    for item in items:
        item = str(item.get("id") if isinstance(item, dict) else item)
        try:
            ids.append(str(uuid.UUID(item)))
            continue
        except ValueError:
            pass
        found = list(Record.objects.filter(table=target, title=item).values_list("pk", flat=True)[:2]) if target else []
        if len(found) != 1:
            raise ToolError(f"{field.key}: no single record titled {item!r} in the linked table.")
        ids.append(str(found[0]))
    return ids if (field.config or {}).get("multiple") else ids[:1]


def _write(record, assignments):
    from tables import links, services

    later = {}
    for field, raw in assignments.items():
        if field.type == "link":
            later[field] = raw
        else:
            services._assign(record, field, _raw(field, raw))
    services.refresh(record)
    record.save()
    for field, raw in later.items():
        links.set_targets(record, field, _link_ids(field, raw))
    if later:
        services.refresh(record)
        record.save()


@tool("list_records", ROWS_READ, """
Records of a table: id, title and values (secret fields masked, hidden fields left out). search filters by text;
at most 100 per call, use offset for more.""",
      {"table": {"type": "string"}, "search": {"type": "string"}, "limit": {"type": "integer"}, "offset": {"type": "integer"}}, ("table",))
def list_records(ctx, table, search="", limit=50, offset=0):
    from tables import services
    from tables.models import Record

    table = _table(ctx, table)
    fields = services.fields_of(table, user=ctx.user)
    records = Record.objects.filter(table=table)
    if search:
        from core import fieldrules

        private = fieldrules.hidden(ctx.user, fieldrules.table_entity(table))
        records = records.filter(title__icontains=search) if private else records.filter(search_text__contains=str(search).lower())
    total = records.count()
    limit = max(1, min(int(limit or 50), MAX_RECORDS))
    offset = max(0, int(offset or 0))
    page = list(records.select_related("table").order_by("title", "created_at")[offset:offset + limit])
    return {"table": table.key, "total": total, "offset": offset, "records": [_record_out(r, fields, ctx.user) for r in page]}


@tool("get_record", ROWS_READ, "One record of a table with all values the person may see.",
      {"table": {"type": "string"}, "id": {"type": "string"}}, ("table", "id"))
def get_record(ctx, table, id):
    from tables import services

    table = _table(ctx, table)
    return _record_out(_record(table, id), services.fields_of(table, user=ctx.user), ctx.user)


def _record(table, ref):
    from tables.models import Record

    try:
        return Record.objects.select_related("table").get(table=table, pk=uuid.UUID(str(ref)))
    except (ValueError, Record.DoesNotExist):
        raise ToolError(f"Unknown record {ref} in {table.key}.")


@tool("create_records", ROWS_WRITE, """
Creates records in a table: a list of {field key or label: value}. Dates as 2026-11-29, numbers as numbers, choices
as one of the options, link fields as record ids or titles of the linked records. At most 100 per call.""",
      {"table": {"type": "string"}, "records": {"type": "array", "items": {"type": "object"}}}, ("table", "records"))
def create_records(ctx, table, records):
    from tables.models import Record

    table = _table(ctx, table, for_rows="edit")
    if len(records) > MAX_RECORDS:
        raise ToolError(f"At most {MAX_RECORDS} records per call.")
    made = []
    for index, values in enumerate(records):
        if not isinstance(values, dict):
            raise ToolError("Each record must be an object of field: value.")
        record = Record(table=table)
        try:
            _write(record, _values_by_key(table, values, ctx.user))
        except (ValidationError, ToolError) as exc:
            text = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            raise ToolError(f"Record {index + 1}: {text}")
        made.append({"id": str(record.pk), "title": record.title})
    return {"table": table.key, "created": made, "summary": _("%(n)s Datensätze in %(table)s angelegt") % {"n": len(made), "table": table.name}}


@tool("update_records", ROWS_WRITE, """
Changes records: a list of {"id": "<record id>", "values": {field: value}}. An empty value empties the field.
At most 100 per call.""",
      {"table": {"type": "string"}, "updates": {"type": "array", "items": {"type": "object"}}}, ("table", "updates"))
def update_records(ctx, table, updates):
    table = _table(ctx, table, for_rows="edit")
    if len(updates) > MAX_RECORDS:
        raise ToolError(f"At most {MAX_RECORDS} records per call.")
    done = []
    for item in updates:
        if not isinstance(item, dict) or "id" not in item:
            raise ToolError('Each update needs "id" and "values".')
        record = _record(table, item["id"])
        try:
            _write(record, _values_by_key(table, item.get("values") or {}, ctx.user))
        except ValidationError as exc:
            raise ToolError(f"{record.title or record.pk}: {' '.join(exc.messages)}")
        done.append({"id": str(record.pk), "title": record.title})
    return {"table": table.key, "updated": done, "summary": _("%(n)s Datensätze in %(table)s geändert") % {"n": len(done), "table": table.name}}


@tool("delete_records", ROWS_WRITE, """
Moves records to the table's recycle bin (they can be brought back there for 30 days). At most 100 per call.""",
      {"table": {"type": "string"}, "ids": {"type": "array", "items": {"type": "string"}}}, ("table", "ids"))
def delete_records(ctx, table, ids):
    table = _table(ctx, table, for_rows="edit")
    if len(ids) > MAX_RECORDS:
        raise ToolError(f"At most {MAX_RECORDS} records per call.")
    gone = []
    for ref in ids:
        record = _record(table, ref)
        record.recycle()
        gone.append(record.title or str(record.pk))
    return {"table": table.key, "deleted": gone, "summary": _("%(n)s Datensätze in %(table)s gelöscht") % {"n": len(gone), "table": table.name}}


# ---------------------------------------------------------------- history

@tool("list_changes", HISTORY, "The latest changes made through AI by this person, newest first, with their ids for undo_change.",
      {"limit": {"type": "integer"}})
def list_changes(ctx, limit=20):
    rows = Change.objects.filter(user=ctx.user)[: max(1, min(int(limit or 20), 100))]
    return {"changes": [{"id": str(c.pk), "summary": c.summary, "tool": c.tool, "source": c.source, "at": c.created_at.isoformat(),
                         "undone": bool(c.undone_at)} for c in rows]}


@tool("undo_change", HISTORY, """
Undoes one change made through AI (an id from list_changes or the change_id a tool returned): what it created is
removed and what it changed is put back. Refused when something was changed again since.""",
      {"id": {"type": "string"}}, ("id",), changing=True)
def undo_change(ctx, id):
    try:
        change = Change.objects.get(pk=uuid.UUID(str(id)))
    except (ValueError, Change.DoesNotExist):
        raise ToolError(f"Unknown change {id}.")
    from core.models import Role

    if change.user_id != ctx.user.pk and ctx.user.role != Role.IT:
        raise Denied(_("Diese Änderung hat jemand anderes gemacht."))
    try:
        recorder.undo(change, request=ctx.request)
    except recorder.UndoError as exc:
        raise ToolError(str(exc))
    return {"undone": str(change.pk), "summary": _("Rückgängig: %(summary)s") % {"summary": change.summary}}
