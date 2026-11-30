"""AI in DataFluss (docs/AI-PLAN.md). Everything here belongs to one server or one computer: none of these
models is a TrackedModel, so nothing syncs, and archive/snapshot.py leaves them out of backups."""
import hashlib
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class Connection(models.Model):
    """A person's own way to an AI provider for the assistant: provider, model, address and key."""

    ANTHROPIC, OPENAI, LOCAL = "anthropic", "openai", "local"
    PROVIDERS = [(ANTHROPIC, "Anthropic (Claude)"), (OPENAI, "OpenAI (GPT)"), (LOCAL, "Lokales Modell (OpenAI-kompatibel)")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_connection")
    provider = models.CharField(max_length=20, choices=PROVIDERS, default=ANTHROPIC)
    model = models.CharField(max_length=100, blank=True, default="")
    base_url = models.CharField(max_length=300, blank=True, default="")  # local models: http://localhost:11434/v1
    key = models.TextField(blank=True, default="")  # encrypted with the vault key, context "ai:<user id>"
    key_hint = models.CharField(max_length=8, blank=True, default="")  # the last characters, to recognise it
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} · {self.provider}"


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


class AccessToken(models.Model):
    """A token an MCP client (Claude Desktop, Claude Code, Codex) signs in with as its person."""

    PREFIX = "dfai_"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_tokens")
    name = models.CharField(max_length=80)
    token_hash = models.CharField(max_length=64, unique=True)
    hint = models.CharField(max_length=12)  # the start of the token, to recognise it in a configuration
    may_change = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @classmethod
    def issue(cls, user, name, may_change=True):
        """A new token: (row, the token in plain text, shown once)."""
        token = cls.PREFIX + secrets.token_urlsafe(32)
        row = cls.objects.create(user=user, name=(name or "MCP").strip()[:80] or "MCP", token_hash=hash_token(token),
                                 hint=token[:12], may_change=may_change)
        return row, token

    @classmethod
    def find(cls, token):
        """The live token's row (with its active user), or None."""
        token = (token or "").strip()
        if not token.startswith(cls.PREFIX):
            return None
        row = cls.objects.select_related("user").filter(token_hash=hash_token(token), revoked_at=None).first()
        if row is None or not row.user.is_active:
            return None
        cls.objects.filter(pk=row.pk).update(last_used=timezone.now())
        return row


class Change(models.Model):
    """One changing tool call made through AI, with what it takes to undo it (ai/recorder.py)."""

    MCP, ASSISTANT = "mcp", "assistant"
    SOURCES = [(MCP, "MCP"), (ASSISTANT, "Assistent")]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    source = models.CharField(max_length=10, choices=SOURCES)
    tool = models.CharField(max_length=60)
    summary = models.CharField(max_length=300)
    entries = models.JSONField(default=list)  # [{"model", "pk", "action": created|changed|deleted, "before", "after_at"}]
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.summary


class Conversation(models.Model):
    """The assistant's conversation with one person: messages in a provider-neutral form and the prepared
    steps that are not applied yet (ai/assistant.py)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="ai_conversations")
    provider = models.CharField(max_length=20, blank=True, default="")  # the format of `messages`
    messages = models.JSONField(default=list)  # as the provider wants them (ai/providers.py)
    log = models.JSONField(default=list)  # what the page shows: [{"role": user|assistant|note|error, "text"}]
    pending = models.JSONField(default=list)  # [{"tool", "args", "summary"}]
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
