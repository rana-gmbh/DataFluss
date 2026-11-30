"""Hybrid logical clock used to order changes between the two servers."""
import re
import threading
import time

from django.conf import settings

STAMP = re.compile(r"^\d{15}-\d{5}-[\w.:-]{1,64}$")
# How far ahead of this clock another node's stamp may be. A device whose stamps lie further in the future
# would win every conflict from then on, and drag this clock along.
MAX_AHEAD_MS = 24 * 3600 * 1000

_lock = threading.Lock()
_last_ms = 0
_counter = 0


def tick():
    global _last_ms, _counter
    with _lock:
        now = int(time.time() * 1000)
        if now > _last_ms:
            _last_ms, _counter = now, 0
        else:
            _counter += 1
        return f"{_last_ms:015d}-{_counter:05d}-{settings.SERVER_ID}"


def acceptable(stamp):
    """Whether a stamp from another node is well-formed and not too far ahead of this clock."""
    return isinstance(stamp, str) and bool(STAMP.match(stamp)) and int(stamp[:15]) <= int(time.time() * 1000) + MAX_AHEAD_MS


def observe(remote):
    """Move the local clock forward when a newer remote stamp arrives."""
    global _last_ms, _counter
    if not acceptable(remote):
        return
    remote_ms, remote_counter = int(remote[:15]), int(remote[16:21])
    with _lock:
        if remote_ms > _last_ms or (remote_ms == _last_ms and remote_counter >= _counter):
            _last_ms, _counter = remote_ms, remote_counter
