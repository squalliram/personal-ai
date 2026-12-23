"""Local Atlas flags and optional, aggregate-only experiment telemetry."""

from __future__ import annotations

import os
from collections.abc import Mapping
from threading import Lock, Thread
from time import sleep
from uuid import UUID

from ._atlas_sdk import AtlasClient, Decision

_POLL_SECONDS = 30
_OFF = Decision(False, None, "flag-unavailable")


class Flags:
    def __init__(self, client: AtlasClient | None = None, *, rollout_id: UUID | None = None) -> None:
        self._client = client
        self._rollout_id = rollout_id
        self._started = False
        self._start_lock = Lock()
        self._ready = False

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Flags:
        values = os.environ if environ is None else environ
        url, token = values.get("ATLAS_BASE_URL"), values.get("ATLAS_SDK_TOKEN")
        if not url or not token:
            return cls()
        try:
            rollout_id = values.get("ATLAS_ROLLOUT_ID")
            return cls(
                AtlasClient(
                    url,
                    token,
                    environment=values.get("ATLAS_ENVIRONMENT", "production"),
                    max_cache_age=2 * _POLL_SECONDS,
                    collect_counts=values.get("ATLAS_COLLECT_COUNTS") == "1",
                ),
                rollout_id=UUID(rollout_id) if rollout_id else None,
            )
        except Exception:
            return cls()

    def _start(self) -> None:
        if not self._started:
            with self._start_lock:
                if not self._started:
                    Thread(target=self._maintain, name="atlas-flags", daemon=True).start()
                    self._started = True

    def _maintain(self) -> None:
        while True:
            self._poll()
            sleep(_POLL_SECONDS)

    def _poll(self) -> None:
        client = self._client
        if client is None:
            return
        try:
            self._ready = client.refresh()
        except Exception:
            self._ready = False
        if self._ready:
            try:
                client.flush()
            except Exception:
                pass

    def evaluate(
        self,
        flag_key: str,
        *,
        subject: UUID | None = None,
        attributes: Mapping[str, str | bool | int | float] | None = None,
    ) -> Decision:
        """Use an opaque rollout ID and non-PII attributes, only for local evaluation."""
        if self._client is None or (subject is not None and not isinstance(subject, UUID)):
            return _OFF
        try:
            self._start()
            if self._ready:
                decision = self._client.evaluate(
                    flag_key, subject=subject or self._rollout_id, attributes=attributes, default=False
                )
                if isinstance(decision.value, bool):
                    return decision
        except Exception:
            pass
        return _OFF

    def record_exposure(self, decision: Decision) -> bool:
        try:
            return self._client is not None and self._ready and self._client.record_exposure(decision)
        except Exception:
            return False

    def record_conversion(self, decision: Decision) -> bool:
        try:
            return self._client is not None and self._ready and self._client.record_conversion(decision)
        except Exception:
            return False
