"""What a change through AI did, so it can be undone (docs/AI-PLAN.md §4).

While `recording()` is active in this thread, every tracked row of the design and of records (tables, masks,
views, printouts) that is created, changed or deleted is noted with its state before. `undo()` deletes what
was created and puts back what was changed or deleted, newest first, through the models' own save and delete,
so the history and sync see an ordinary edit. It refuses when one of the rows was changed again since.
"""
import threading
from contextlib import contextmanager

from django.apps import apps
from django.db import transaction
from django.db.models.signals import post_save, pre_delete, pre_save
from django.utils import timezone
from django.utils.translation import gettext as _

from core.models import TrackedModel

WATCHED_APPS = {"tables", "masks", "prints"}
WATCHED_MODELS = {"core.savedview"}

_state = threading.local()


class UndoError(Exception):
    """The message is shown to the person."""


def _watched(sender):
    return issubclass(sender, TrackedModel) and (sender._meta.app_label in WATCHED_APPS or sender._meta.label_lower in WATCHED_MODELS)


def _snapshot(instance):
    return {f.attname: f.value_to_string(instance) for f in instance._meta.concrete_fields if not f.primary_key}


def _book():
    return getattr(_state, "book", None)


def _before_save(sender, instance, raw=False, **kwargs):
    book = _book()
    if book is None or raw or not _watched(sender):
        return
    key = (sender._meta.label_lower, str(instance.pk))
    if key in book["seen"]:
        return
    existing = None if instance._state.adding else sender._base_manager.filter(pk=instance.pk).first()
    book["seen"].add(key)
    if existing is None:
        book["entries"].append({"model": key[0], "pk": key[1], "action": "created"})
    else:
        book["entries"].append({"model": key[0], "pk": key[1], "action": "changed", "before": _snapshot(existing)})


def _after_save(sender, instance, raw=False, **kwargs):
    book = _book()
    if book is None or raw or not _watched(sender):
        return
    book["after"][(sender._meta.label_lower, str(instance.pk))] = instance.updated_at.isoformat() if instance.updated_at else ""


def _before_delete(sender, instance, **kwargs):
    book = _book()
    if book is None or not _watched(sender):
        return
    key = (sender._meta.label_lower, str(instance.pk))
    book["after"].pop(key, None)
    for entry in book["entries"]:
        if (entry["model"], entry["pk"]) == key and entry["action"] == "created":
            entry["action"] = "gone"  # made and removed in the same change: nothing to undo
            return
    previous = next((e for e in book["entries"] if (e["model"], e["pk"]) == key), None)
    before = previous["before"] if previous else _snapshot(instance)
    if previous:
        book["entries"].remove(previous)
    book["seen"].add(key)
    book["entries"].append({"model": key[0], "pk": key[1], "action": "deleted", "before": before})


pre_save.connect(_before_save, dispatch_uid="ai_recorder_pre_save")
post_save.connect(_after_save, dispatch_uid="ai_recorder_post_save")
pre_delete.connect(_before_delete, dispatch_uid="ai_recorder_pre_delete")


@contextmanager
def recording():
    """Collects the entries of what happens inside; yields a list that is filled when the block ends."""
    outer = _book()
    book = {"entries": [], "seen": set(), "after": {}}
    _state.book = book
    result = []
    try:
        yield result
    finally:
        _state.book = outer
        for entry in book["entries"]:
            if entry["action"] == "gone":
                continue
            entry["after_at"] = book["after"].get((entry["model"], entry["pk"]), "")
            result.append(entry)
        if outer is not None:  # a change inside another one belongs to the outer one too
            for entry in result:
                key = (entry["model"], entry["pk"])
                if key not in outer["seen"]:
                    outer["seen"].add(key)
                    outer["entries"].append(dict(entry))
                outer["after"][key] = entry.get("after_at", "")


def _restore(model, pk, before):
    instance = model._base_manager.filter(pk=pk).first()
    if instance is None:
        instance = model(pk=pk)
    for field in model._meta.concrete_fields:
        if field.primary_key or field.attname not in before:
            continue
        raw = before[field.attname]
        setattr(instance, field.attname, None if raw is None else field.to_python(raw))
    instance.save()


def conflicts(entries):
    """Names of rows changed again since the change (so undoing it would overwrite someone's work)."""
    found = []
    for entry in entries:
        if entry["action"] == "deleted":
            continue
        model = apps.get_model(entry["model"])
        instance = model._base_manager.filter(pk=entry["pk"]).first()
        if instance is None:
            continue
        now = instance.updated_at.isoformat() if instance.updated_at else ""
        if entry.get("after_at") and now != entry["after_at"]:
            found.append(str(instance)[:60])
    return found


def _restamp(change):
    """Rows put back by an undo carry a new time stamp; earlier changes of the same rows take it over, so they
    can still be undone afterwards (undoing newest first)."""
    stamps = {}
    for entry in change.entries:
        if entry["action"] == "created":
            continue
        instance = apps.get_model(entry["model"])._base_manager.filter(pk=entry["pk"]).first()
        if instance is not None and instance.updated_at:
            stamps[(entry["model"], entry["pk"])] = instance.updated_at.isoformat()
    if not stamps:
        return
    for earlier in type(change).objects.filter(created_at__lt=change.created_at, undone_at=None):
        touched = False
        for entry in earlier.entries:
            key = (entry["model"], entry["pk"])
            if key in stamps:
                entry["after_at"], touched = stamps[key], True
        if touched:
            earlier.save(update_fields=["entries"])


def undo(change, request=None):
    """Undoes a Change (ai.models.Change); raises UndoError when that is not possible any more."""
    from core import audit

    if change.undone_at:
        raise UndoError(_("Diese Änderung wurde schon rückgängig gemacht."))
    later = type(change).objects.filter(created_at__gt=change.created_at, undone_at=None).exclude(pk=change.pk)
    touched = {(e["model"], e["pk"]) for e in change.entries}
    if any((e["model"], e["pk"]) in touched for c in later for e in c.entries):
        raise UndoError(_("Eine spätere KI-Änderung baut darauf auf. Bitte zuerst diese rückgängig machen."))
    if names := conflicts(change.entries):
        raise UndoError(_("Seitdem wurde etwas daran geändert: %(names)s. Bitte von Hand anpassen.") % {"names": ", ".join(names[:5])})
    with transaction.atomic():
        for entry in reversed(change.entries):
            model = apps.get_model(entry["model"])
            if entry["action"] == "created":
                instance = model._base_manager.filter(pk=entry["pk"]).first()
                if instance is not None:
                    instance.delete()
            else:
                _restore(model, entry["pk"], entry["before"])
        change.undone_at = timezone.now()
        change.save(update_fields=["undone_at"])
        _restamp(change)
        audit.log("ai", f"KI-Änderung rückgängig: {change.summary}"[:300], request=request, user=change.user if request is None else None)
