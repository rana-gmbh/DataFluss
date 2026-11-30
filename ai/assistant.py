"""The assistant inside DataFluss (docs/AI-PLAN.md §6): a conversation with the person's own provider that uses
the tools of ai/tools.py.

Changes are prepared, not done. A changing tool runs against the database as it would be after the steps
prepared so far: those are replayed in a transaction that is always rolled back, and the new call runs on top.
So the model sees a consistent state while nothing is saved, and no transaction stays open while it thinks.
"Anwenden" replays the prepared steps for real, in one transaction, each as one ai.Change that can be undone.
"""
import json
import time
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.translation import get_language, gettext as _, ngettext

from core.models import SchoolSettings

from . import providers, tools
from .models import Change, Connection, Conversation

MAX_ROUNDS = 12  # model turns per message, so a confused model cannot loop for ever
TIME_BUDGET = 45  # seconds per request; then the page asks to go on (the server's worker timeout is 120 s)
MAX_RESULT = 60_000  # characters of one tool result sent to the model
KEEP_DAYS = 30
NOT_IN_ASSISTANT = {"undo_change"}  # the page has its own undo buttons

SYSTEM = """You are the assistant of DataFluss, an application for databases of one's own tables (similar to Airtable or Ninox).
The person you talk to administers the database "{database}". Help them design, adjust and fill it.

How to work:
- Read before you change: describe_database, then get_table for the tables involved. Use guide for exact formats.
- Changing tools do not save anything: they PREPARE a step. The person sees the prepared steps and applies them with a
  button. Say clearly what you prepared and ask them to check and apply it. Never claim something is saved.
- For a new database or several linked tables, write one template and call create_tables_from_template with apply=true
  (a check without apply first is good when the template is large).
- Ask back when the goal is unclear, but keep it short; propose sensible fields yourself.
- Name tables, fields and options in the person's language ({language}); keep keys short (a-z, 0-9, _).
- Records: {rows}
- Records created in prepared steps get their final ids when applied; link to them by title, not by id.
- Answer briefly and plainly, in {language}. No Markdown tables; short lists are fine."""
ROWS_ON = "you may read and change records with the record tools, within the person's rights."
ROWS_OFF = "you may NOT read or change records here; only the design. Say so if the person asks for records."


class AssistantError(Exception):
    """The message is shown to the person."""


def _language():
    return {"de": "German", "en": "English", "zh-hans": "Chinese (simplified)", "zh-hant": "Chinese (traditional)"}.get(get_language() or "de", "German")


def system_prompt():
    school = SchoolSettings.load()
    return SYSTEM.format(database=school.name, language=_language(), rows=ROWS_ON if school.ai_rows else ROWS_OFF)


def conversation_for(user):
    """The person's current conversation (a new one after KEEP_DAYS without use)."""
    Conversation.objects.filter(updated_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()
    return Conversation.objects.filter(user=user).first() or Conversation.objects.create(user=user)


def tool_list(ctx):
    out = []
    for item in tools.available(ctx):
        if item.name in NOT_IN_ASSISTANT:
            continue
        schema = item.schema()
        schema["properties"].pop("dry_run", None)
        out.append({"name": item.name, "description": item.description, "schema": schema})
    return out


class _Rollback(Exception):
    def __init__(self, result):
        self.result = result


def _replay(ctx, pending):
    for step in pending:
        try:
            tools.call(ctx, step["tool"], step["args"], record_change=False)
        except tools.ToolError as exc:
            raise AssistantError(_("Die vorbereiteten Schritte passen nicht mehr zur Datenbank (%(problem)s). Bitte verwerfen.") % {"problem": exc})


def preview(ctx, pending, name, args):
    """Runs a tool on top of the prepared steps and rolls everything back. Returns its result."""
    try:
        with transaction.atomic():
            _replay(ctx, pending)
            raise _Rollback(tools.call(ctx, name, args, record_change=False))
    except _Rollback as done:
        return done.result


def _execute(ctx, conversation, call):
    """(text for the model, is_error) for one tool call; a changing call becomes a prepared step."""
    item = tools.TOOLS.get(call.name)
    if item is None or item.name in NOT_IN_ASSISTANT:
        return f"Unknown tool: {call.name}", True
    args = {k: v for k, v in (call.args or {}).items() if k != "dry_run"}
    try:
        result = preview(ctx, conversation.pending, call.name, args)
    except tools.ToolError as exc:
        return str(exc), True
    except AssistantError as exc:
        return str(exc), True
    if item.changing and result.get("saved") is not False:
        result.pop("change_id", None)
        conversation.pending = [*conversation.pending, {"tool": call.name, "args": args, "summary": str(result.get("summary") or call.name)}]
        result = {**result, "prepared": True, "saved": False,
                  "note": "Prepared, not saved. The person applies the prepared steps with a button."}
    text = json.dumps(result, ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT:
        text = text[:MAX_RESULT] + " … (cut off; ask for less, e.g. one table)"
    return text, False


def connection_of(user):
    connection = Connection.objects.filter(user=user).first()
    if connection is None or (connection.provider != Connection.LOCAL and not connection.key):
        raise AssistantError(_("Bitte zuerst unter Einstellungen → KI einen Anbieter und Schlüssel eintragen."))
    return connection


def send(conversation, user, text="", request=None):
    """Adds the person's message (or goes on after a pause) and lets the model work until it answers or the
    time budget is used. Returns {"more": bool}: whether the page should ask it to go on."""
    if not tools.may_use(user):
        raise AssistantError(_("KI ist ausgeschaltet oder Ihre Rolle darf sie nicht nutzen."))
    connection = connection_of(user)
    if conversation.provider and conversation.provider != connection.provider:
        conversation.messages, conversation.pending = [], []  # another provider cannot read the old messages
        conversation.log = [*conversation.log, {"role": "note", "text": _("Neuer Anbieter: das Gespräch beginnt von vorn.")}]
    conversation.provider = connection.provider
    if text:
        text = text.strip()[:8000]
        conversation.messages = [*conversation.messages, providers.user_message(connection, text)]
        conversation.log = [*conversation.log, {"role": "user", "text": text}]
    elif not conversation.messages:
        return {"more": False}
    ctx = tools.Context(user=user, source=Change.ASSISTANT, request=None)
    tool_defs = tool_list(ctx)
    started, more = time.monotonic(), False
    for _round in range(MAX_ROUNDS):
        try:
            reply = providers.turn(connection, system_prompt(), conversation.messages, tool_defs)
        except providers.ProviderError as exc:
            conversation.log = [*conversation.log, {"role": "error", "text": str(exc)}]
            break
        conversation.messages = [*conversation.messages, reply.message]
        if reply.text:
            conversation.log = [*conversation.log, {"role": "assistant", "text": reply.text}]
        if not reply.calls:
            break
        results = [(call.id, *_execute(ctx, conversation, call)) for call in reply.calls]
        conversation.messages = [*conversation.messages, *providers.tool_results(connection, results)]
        conversation.save()
        if time.monotonic() - started > TIME_BUDGET:
            more = True
            break
    else:
        conversation.log = [*conversation.log, {"role": "note", "text": _("Der Assistent hat nach vielen Schritten angehalten. Schreiben Sie „weiter“, wenn er fortfahren soll.")}]
    conversation.save()
    return {"more": more}


def apply(conversation, user, request=None):
    """Saves the prepared steps, each as one undoable change. Returns how many."""
    if not tools.may_use(user):
        raise AssistantError(_("KI ist ausgeschaltet oder Ihre Rolle darf sie nicht nutzen."))
    steps = list(conversation.pending)
    if not steps:
        return 0
    ctx = tools.Context(user=user, source=Change.ASSISTANT, request=request)
    try:
        with transaction.atomic():
            for step in steps:
                tools.call(ctx, step["tool"], step["args"])
    except tools.ToolError as exc:
        raise AssistantError(_("Nicht angewendet, nichts wurde gespeichert: %(problem)s") % {"problem": exc})
    conversation.pending = []
    _note(conversation, ngettext("%(n)s vorbereiteter Schritt wurde angewendet.", "%(n)s vorbereitete Schritte wurden angewendet.", len(steps)) % {"n": len(steps)},
          f"(DataFluss: the person applied the {len(steps)} prepared steps; they are saved now.)")
    return len(steps)


def discard(conversation):
    if conversation.pending:
        conversation.pending = []
        _note(conversation, _("Die vorbereiteten Schritte wurden verworfen."),
              "(DataFluss: the person discarded the prepared steps; nothing of them was saved.)")


def _note(conversation, shown, for_model):
    conversation.log = [*conversation.log, {"role": "note", "text": shown}]
    if conversation.messages:
        conversation.messages = [*conversation.messages, {"role": "user", "content": for_model}]
    conversation.save()
