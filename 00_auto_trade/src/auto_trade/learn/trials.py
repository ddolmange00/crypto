"""Append-only research campaign, trial, and final-holdout access ledger."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    acceptance_spec_digest: str
    final_holdout_id: str
    registered_at: datetime

    def __post_init__(self) -> None:
        for name in ("campaign_id", "acceptance_spec_digest", "final_holdout_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.registered_at, "registered_at")


@dataclass(frozen=True)
class TrialRecord:
    trial_id: str
    campaign_id: str
    hypothesis: str
    code_digest: str
    data_digest: str
    config_digest: str
    created_at: datetime

    def __post_init__(self) -> None:
        for name in (
            "trial_id",
            "campaign_id",
            "hypothesis",
            "code_digest",
            "data_digest",
            "config_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        _aware(self.created_at, "created_at")


@dataclass(frozen=True)
class HoldoutAccess:
    campaign_id: str
    holdout_id: str
    requested_at: datetime
    reason: str


class InMemoryTrialLedger:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._campaigns: dict[str, Campaign] = {}
        self._trials: dict[str, TrialRecord] = {}
        self._holdout_access: dict[str, HoldoutAccess] = {}

    def register_campaign(self, campaign: Campaign) -> Campaign:
        with self._lock:
            existing = self._campaigns.get(campaign.campaign_id)
            if existing is not None:
                if existing != campaign:
                    raise RuntimeError("campaign id conflict")
                return existing
            self._campaigns[campaign.campaign_id] = campaign
            return campaign

    def append_trial(self, trial: TrialRecord) -> TrialRecord:
        with self._lock:
            if trial.campaign_id not in self._campaigns:
                raise RuntimeError("trial campaign does not exist")
            existing = self._trials.get(trial.trial_id)
            if existing is not None:
                if existing != trial:
                    raise RuntimeError("trial id conflict")
                return existing
            self._trials[trial.trial_id] = trial
            return trial

    def access_final_holdout(
        self,
        campaign_id: str,
        *,
        requested_at: datetime,
        reason: str,
    ) -> HoldoutAccess:
        _aware(requested_at, "requested_at")
        reason = _text(reason, "reason")
        with self._lock:
            campaign = self._campaigns.get(campaign_id)
            if campaign is None:
                raise RuntimeError("campaign does not exist")
            if campaign_id in self._holdout_access:
                raise RuntimeError("final holdout was already accessed")
            access = HoldoutAccess(
                campaign_id=campaign_id,
                holdout_id=campaign.final_holdout_id,
                requested_at=requested_at,
                reason=reason,
            )
            self._holdout_access[campaign_id] = access
            return access

