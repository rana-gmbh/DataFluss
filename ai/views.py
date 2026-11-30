"""Einstellungen → KI and the MCP endpoint (docs/AI-PLAN.md §3, §5)."""
import json
import os
import plistlib
import sys
from pathlib import Path

from django.contrib import messages
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from core import audit
from core.models import SchoolSettings
from core.permissions import require

from . import mcp, providers, recorder, tools
from .models import AccessToken, Change, Connection

MAX_BODY = 2 * 1024 * 1024


# ---------------------------------------------------------------- MCP over HTTP

def _rpc_refusal(status, message):
    response = JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": message}}, status=status)
    if status == 401:
        response["WWW-Authenticate"] = 'Bearer realm="DataFluss"'
    return response


@csrf_exempt
def mcp_endpoint(request):
    """Streamable HTTP transport, without a server stream: every POST gets its answer as JSON."""
    if not SchoolSettings.load().ai_enabled:
        raise Http404
    if request.method != "POST":
        response = HttpResponse(status=405)
        response["Allow"] = "POST"
        return response
    auth = request.headers.get("Authorization", "")
    row = AccessToken.find(auth[7:]) if auth.startswith("Bearer ") else None
    if row is None:
        return _rpc_refusal(401, _("Unbekannter oder widerrufener Zugang."))
    if not row.user.can("ai.use"):
        return _rpc_refusal(403, _("Ihre Rolle darf KI nicht nutzen."))
    if len(request.body) > MAX_BODY:
        return _rpc_refusal(413, _("Die Anfrage ist zu groß."))
    try:
        message = json.loads(request.body or b"null")
    except ValueError:
        return JsonResponse({"jsonrpc": "2.0", "id": None, "error": {"code": mcp.PARSE_ERROR, "message": "Parse error"}}, status=400)
    ctx = tools.Context(user=row.user, source=Change.MCP, may_change=row.may_change)
    answer = mcp.Server(ctx).handle(message)
    if answer is None:
        return HttpResponse(status=202)
    return JsonResponse(answer, safe=False, json_dumps_params={"ensure_ascii": False, "default": str})


# ---------------------------------------------------------------- Einstellungen → KI

def _server_owned():
    """On a computer connected to a server the switches belong to the server (sync/middleware.py)."""
    return bool(os.environ.get("SYNC_TOKEN"))


def _desktop_command():
    """For the Claude Desktop snippet on a computer: the executable of the running app (also the test app),
    and the id of this database, which the app's `--mcp` finds even when two databases share a name."""
    command = "/Applications/DataFluss.app/Contents/MacOS/schulverwaltung"
    if getattr(sys, "frozen", False):
        bundle = next((p for p in Path(sys.executable).parents if p.suffix == ".app"), None)
        if bundle is not None:
            try:
                with open(bundle / "Contents" / "Info.plist", "rb") as handle:
                    command = str(bundle / "Contents" / "MacOS" / plistlib.load(handle)["CFBundleExecutable"])
            except (OSError, KeyError, plistlib.InvalidFileException):
                pass
    server_id = os.environ.get("SERVER_ID", "")
    database = server_id.removeprefix("client-") if server_id.startswith("client-") else os.environ.get("SCHULE_CLIENT_DB_NAME", "")
    return {"command": command, "database": database}


def _context(request, extra=None):
    school = SchoolSettings.load()
    connection = Connection.objects.filter(user=request.user).first()
    tokens = AccessToken.objects.filter(user=request.user, revoked_at=None)
    from archive import plan

    return {
        "school": school, "connection": connection, "providers": Connection.PROVIDERS, "defaults": providers.DEFAULT_MODELS,
        "tokens": tokens, "changes": Change.objects.filter(user=request.user).select_related("user")[:30],
        "server_owned": _server_owned(), "may_switch": request.user.can("admin.school"), "may_use": request.user.can("ai.use"),
        "mcp_url": request.build_absolute_uri("/mcp/"), "on_computer": plan.is_client(), "active_nav": "settings_home",
        "desktop": _desktop_command() if plan.is_client() else None,
        **(extra or {}),
    }


@require("settings.open")
def ai_settings(request):
    if not (request.user.can("admin.school") or request.user.can("ai.use")):
        raise Http404
    return render(request, "ai/settings.html", _context(request))


@require("admin.school")
@require_POST
def ai_switch(request):
    if _server_owned():
        messages.error(request, _("Diese Einstellung gehört dem Server und wird dort geändert."))
        return redirect("ai_settings")
    on = request.POST.get("ai_enabled") == "1"
    rows = on and request.POST.get("ai_rows") == "1"
    SchoolSettings.load()
    SchoolSettings.objects.filter(pk=1).update(ai_enabled=on, ai_rows=rows)
    audit.log("settings", f"KI {'eingeschaltet' if on else 'ausgeschaltet'}" + (", mit Datensätzen" if rows else ""), request=request)
    messages.success(request, _("KI ist jetzt eingeschaltet.") if on else _("KI ist jetzt ausgeschaltet."))
    return redirect("ai_settings")


@require("ai.use")
@require_POST
def ai_connection(request):
    connection = Connection.objects.filter(user=request.user).first() or Connection(user=request.user)
    if request.POST.get("action") == "remove":
        if connection.pk:
            connection.delete()
        audit.log("settings", "KI-Verbindung entfernt", request=request)
        messages.success(request, _("Die Verbindung wurde entfernt."))
        return redirect("ai_settings")
    provider = request.POST.get("provider", "")
    if provider not in dict(Connection.PROVIDERS):
        messages.error(request, _("Bitte einen Anbieter wählen."))
        return redirect("ai_settings")
    try:
        base_url = providers.clean_base_url(provider, request.POST.get("base_url", ""))
    except providers.ProviderError as exc:
        messages.error(request, str(exc))
        return redirect("ai_settings")
    connection.provider, connection.base_url = provider, base_url
    connection.model = request.POST.get("model", "").strip()[:100]
    key = request.POST.get("key", "").strip()
    if key:
        providers.store_key(connection, key)
    elif provider != connection.provider and provider != Connection.LOCAL:
        connection.key, connection.key_hint = "", ""
    if provider != Connection.LOCAL and not connection.key:
        messages.error(request, _("Bitte den API-Schlüssel eingeben."))
        return redirect("ai_settings")
    connection.save()
    audit.log("settings", f"KI-Verbindung gespeichert: {connection.get_provider_display()}", request=request)
    if request.POST.get("action") == "test":
        try:
            providers.test(connection)
            messages.success(request, _("Die Verbindung funktioniert."))
        except providers.ProviderError as exc:
            messages.error(request, str(exc))
    else:
        messages.success(request, _("Gespeichert."))
    return redirect("ai_settings")


@require("ai.use")
@require_POST
def ai_token_new(request):
    row, token = AccessToken.issue(request.user, request.POST.get("name", ""), may_change=request.POST.get("may_change") == "1")
    audit.log("settings", f"MCP-Zugang angelegt: {row.name}", request=request)
    return render(request, "ai/settings.html", _context(request, {"new_token": token, "new_token_row": row}))


@require("ai.use")
@require_POST
def ai_token_revoke(request, pk):
    row = get_object_or_404(AccessToken, pk=pk, user=request.user, revoked_at=None)
    row.revoked_at = timezone.now()
    row.save(update_fields=["revoked_at"])
    audit.log("settings", f"MCP-Zugang widerrufen: {row.name}", request=request)
    messages.success(request, _("Der Zugang wurde widerrufen."))
    return redirect("ai_settings")


@require("ai.use")
@require_POST
def ai_change_undo(request, pk):
    change = get_object_or_404(Change, pk=pk)
    if change.user_id != request.user.pk and not request.user.can("admin.school"):
        raise Http404
    try:
        recorder.undo(change, request=request)
        messages.success(request, _("Rückgängig gemacht: %(summary)s") % {"summary": change.summary})
    except recorder.UndoError as exc:
        messages.error(request, str(exc))
    target = request.POST.get("next", "")
    # Only a path of this site: "//host" and "/\\host" would lead elsewhere.
    return redirect(target if target.startswith("/") and not target.startswith(("//", "/\\")) else "ai_settings")
