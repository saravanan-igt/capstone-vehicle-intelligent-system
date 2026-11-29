"""Resolves the credit-risk model for a lender: its own ACTIVE model, else the platform baseline (if allowed).
Artifacts are verified against the SHA-256 recorded at training time before they are deserialised."""

import hashlib
import json
import logging
import threading
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.models import ModelVersion
from app.infrastructure.storage import DocumentStore
from app.ml.model import EligibilityModel, RiskModel

log = logging.getLogger(__name__)


class ModelRegistry:
    def __init__(self, store: DocumentStore, baseline: Callable[[], RiskModel | None], allow_baseline: bool) -> None:
        self.store = store
        self._baseline = baseline
        self.allow_baseline = allow_baseline
        self._cache: dict[str, EligibilityModel] = {}
        self._lock = threading.Lock()

    @property
    def baseline(self) -> RiskModel | None:
        return self._baseline()

    def active_version(self, session: Session, tenant_id: str) -> ModelVersion | None:
        return session.scalar(select(ModelVersion).where(ModelVersion.tenant_id == tenant_id,
                                                         ModelVersion.status == "ACTIVE"))

    def load(self, row: ModelVersion) -> EligibilityModel:
        with self._lock:
            cached = self._cache.get(row.id)
        if cached is not None:
            return cached
        if not row.artifact_key or not row.artifact_sha256 or not row.card_json:
            raise RuntimeError(f"model {row.id} has no artifact")
        data = self.store.get(row.artifact_key)
        if hashlib.sha256(data).hexdigest() != row.artifact_sha256:
            raise RuntimeError(f"model {row.id} artifact hash mismatch; refusing to load")
        model = EligibilityModel.from_bytes(data, json.loads(row.card_json))
        with self._lock:
            self._cache[row.id] = model
        return model

    def resolve(self, session: Session, tenant_id: str) -> RiskModel | None:
        row = self.active_version(session, tenant_id)
        if row is not None:
            try:
                return self.load(row)
            except Exception:  # an unusable model sends applications to manual review, never auto-approval
                log.exception("active model %s for tenant could not be loaded", row.id)
                return None
        return self.baseline if self.allow_baseline else None
