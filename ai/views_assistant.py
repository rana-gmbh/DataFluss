"""The assistant's page (docs/AI-PLAN.md §6): /ki/."""
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_POST

from core.models import SchoolSettings
from core.permissions import require

from . import assistant, tools
from .models import Connection


def _ready(request):
    if not tools.may_use(request.user):
        raise Http404


def _state(request, conversation):
    return {"conversation": conversation, "log": conversation.log[-200:], "pending": conversation.pending,
            "connection": Connection.objects.filter(user=request.user).first(), "rows": SchoolSettings.load().ai_rows,
            "active_nav": "ai_assistant"}


@require("ai.use")
def assistant_page(request):
    _ready(request)
    return render(request, "ai/assistant.html", _state(request, assistant.conversation_for(request.user)))


@require("ai.use")
@require_POST
def assistant_send(request):
    """Answers with the new state of the conversation as HTML parts; "more" asks the page to go on."""
    _ready(request)
    conversation = assistant.conversation_for(request.user)
    try:
        result = assistant.send(conversation, request.user, request.POST.get("text", ""), request=request)
    except assistant.AssistantError as exc:
        conversation.log = [*conversation.log, {"role": "error", "text": str(exc)}]
        conversation.save()
        result = {"more": False}
    state = _state(request, conversation)
    return JsonResponse({"more": result["more"], "log": render_to_string("ai/_log.html", state, request=request),
                         "pending": render_to_string("ai/_pending.html", state, request=request)})


@require("ai.use")
@require_POST
def assistant_apply(request):
    _ready(request)
    conversation = assistant.conversation_for(request.user)
    try:
        n = assistant.apply(conversation, request.user, request=request)
        if n:
            messages.success(request, ngettext("%(n)s Schritt wurde gespeichert. Unter Einstellungen → KI lässt er sich rückgängig machen.",
                                               "%(n)s Schritte wurden gespeichert. Unter Einstellungen → KI lassen sie sich rückgängig machen.", n) % {"n": n})
    except assistant.AssistantError as exc:
        messages.error(request, str(exc))
    return redirect("ai_assistant")


@require("ai.use")
@require_POST
def assistant_discard(request):
    _ready(request)
    assistant.discard(assistant.conversation_for(request.user))
    return redirect("ai_assistant")


@require("ai.use")
@require_POST
def assistant_new(request):
    _ready(request)
    request.user.ai_conversations.all().delete()
    return redirect("ai_assistant")
