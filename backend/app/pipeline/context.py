"""Shared state for a pipeline run: DB connection, episode row, logging, progress."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from .. import runtime_config
from ..providers.base import ProviderBundle
from ..providers.budgeted import budgeted_bundle
from ..security import iso
from ..settings import Settings

STAGE_WEIGHTS: dict[str, tuple[float, float]] = {
    # stage -> (start_progress, end_progress)
    "RESEARCHING": (0.0, 0.12),
    "SCRIPTING": (0.12, 0.22),
    "STORYBOARDING": (0.22, 0.32),
    "GENERATING_IMAGES": (0.32, 0.56),
    "INSPECTING_IMAGES": (0.56, 0.62),
    "GENERATING_NARRATION": (0.62, 0.72),
    "RENDERING": (0.72, 0.92),
    "INSPECTING_VIDEO": (0.92, 1.0),
}


@dataclass
class StageContext:
    conn: sqlite3.Connection
    episode_id: str
    job_id: str
    settings: Settings
    providers: ProviderBundle
    stage: str = "QUEUED"
    # Incremented by the orchestrator when video QA sends scenes back for
    # correction, so a correction round gets its own image attempt budget.
    correction_round: int = 0

    def __post_init__(self) -> None:
        # Every metered call goes through the ledger and the reply cache, so a
        # resumed episode does not pay twice for work it already has.
        self.providers = budgeted_bundle(
            self.conn, self.providers, runtime_config.ai_caps(), episode_id=self.episode_id
        )

    # -- episode helpers -------------------------------------------------------
    def episode(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM episodes WHERE id=?", (self.episode_id,)).fetchone()
        if row is None:
            raise RuntimeError(f"Episode {self.episode_id} disappeared")
        return dict(row)

    def update_episode(self, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = iso()
        assignments = ", ".join(f"{key}=?" for key in fields)
        self.conn.execute(
            f"UPDATE episodes SET {assignments} WHERE id=?",
            (*fields.values(), self.episode_id),
        )

    def log(
        self,
        message: str,
        *,
        level: str = "info",
        data: dict[str, Any] | None = None,
        stage: str | None = None,
    ) -> None:
        self.conn.execute(
            "INSERT INTO job_events(job_id, episode_id, level, stage, message, data, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                self.job_id,
                self.episode_id,
                level,
                stage or self.stage,
                message,
                json.dumps(data, default=str) if data else None,
                iso(),
            ),
        )

    # -- stage helpers ---------------------------------------------------------
    def enter(self, stage: str, detail: str | None = None) -> None:
        self.stage = stage
        start, _ = STAGE_WEIGHTS.get(stage, (0.0, 0.0))
        # Reaching a new stage means the previous attempt got past whatever failed.
        # Leaving the old message in place makes a healthy run look broken; the
        # history is still in job_events for anyone who needs it.
        self.conn.execute("UPDATE episodes SET error=NULL WHERE id=?", (self.episode_id,))
        self.update_episode(status=stage, stage_detail=detail, progress=round(start, 3))
        self.conn.execute(
            "UPDATE jobs SET stage=?, progress=?, updated_at=?, heartbeat_at=? WHERE id=?",
            (stage, round(start, 3), iso(), iso(), self.job_id),
        )
        self.log(f"Stage {stage} started" + (f": {detail}" if detail else ""), stage=stage)

    def set_progress(self, fraction_within_stage: float, detail: str | None = None) -> None:
        start, end = STAGE_WEIGHTS.get(self.stage, (0.0, 1.0))
        fraction = max(0.0, min(1.0, fraction_within_stage))
        progress = round(start + (end - start) * fraction, 3)
        self.update_episode(progress=progress, stage_detail=detail)
        self.conn.execute(
            "UPDATE jobs SET progress=?, heartbeat_at=?, updated_at=? WHERE id=?",
            (progress, iso(), iso(), self.job_id),
        )

    def heartbeat(self) -> None:
        self.conn.execute(
            "UPDATE jobs SET heartbeat_at=?, updated_at=? WHERE id=?", (iso(), iso(), self.job_id)
        )
