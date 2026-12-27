"""Crash-safe, append-only SQLite logger for one harness run.

Stdlib only. Every public write is one committed transaction. Large or
binary payloads go to runs/<run_id>/blobs/<sha256> after a temp write,
fsync, and rename. A resumed run opens a new session so monotonic clocks
from the old process are never mixed with the new one.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1
INLINE_LIMIT = 4096
CLOCKS = (
    "prompt_built",
    "request_sent",
    "first_token",
    "last_token",
    "tool_start",
    "tool_end",
    "step_end",
)
END_REASONS = (
    "completed",
    "hour_cap",
    "dollar_cap",
    "killed",
    "error",
    "gave_up",
)
SPEC_SOURCES = ("brief_only", "qwen_spec", "opus_spec")
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

RUN_FIELDS = (
    "spec_source",
    "escalation_allowed",
    "web_allowed",
    "brief_sha256",
    "spec_sha256",
    "model_name",
    "model_file_sha256",
    "harness_version",
    "image_digest",
    "pack_sha256",
    "llama_cpp_commit",
    "quant",
    "mmproj_sha256",
    "context_tokens",
    "temperature",
    "top_p",
    "seed",
    "config_json",
    "box_hourly_microdollars",
    "gpu_name",
    "hour_cap",
    "dollar_cap",
)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _as_bytes(payload: str | bytes) -> bytes:
    if isinstance(payload, bytes):
        return payload
    return payload.encode("utf-8")


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class RunLog:
    def __init__(
        self,
        run_dir: Path,
        conn: sqlite3.Connection,
        session_id: int,
        mono_base: float,
    ) -> None:
        self.run_dir = run_dir
        self.db_path = run_dir / "run.db"
        self.blobs_dir = run_dir / "blobs"
        self.conn = conn
        self.session_id = session_id
        self.mono_base = mono_base

    @classmethod
    def create(cls, runs_dir: str | Path, run_id: str, **fields: Any) -> "RunLog":
        runs_dir = Path(runs_dir)
        run_dir = runs_dir / run_id
        db_path = run_dir / "run.db"
        if db_path.exists():
            raise FileExistsError(f"run already exists: {db_path}")
        run_dir.mkdir(parents=True, exist_ok=True)
        (run_dir / "blobs").mkdir(exist_ok=True)
        conn = _connect(db_path)
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        log = cls(run_dir, conn, session_id=0, mono_base=0.0)
        log._insert_run(run_id, fields)
        log._start_session()
        return log

    @classmethod
    def resume(cls, runs_dir: str | Path, run_id: str) -> "RunLog":
        run_dir = Path(runs_dir) / run_id
        db_path = run_dir / "run.db"
        if not db_path.is_file():
            raise FileNotFoundError(f"missing {db_path}")
        conn = _connect(db_path)
        row = conn.execute("SELECT ended_at FROM run WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            raise RuntimeError(f"run row missing in {db_path}")
        if row["ended_at"] is not None:
            raise RuntimeError(f"run {run_id} already ended")
        log = cls(run_dir, conn, session_id=0, mono_base=0.0)
        log._start_session()
        return log

    def close(self) -> None:
        self.conn.close()

    def mono_ms(self) -> int:
        return int((time.monotonic() - self.mono_base) * 1000)

    def begin_step(self, task_id: str | None = None) -> int:
        started = utc_now()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO steps (session_id, task_id, started_at) VALUES (?, ?, ?)",
                (self.session_id, task_id, started),
            )
            return int(cur.lastrowid)

    def mark(self, step_id: int, clock: str) -> None:
        if clock not in CLOCKS:
            raise ValueError(f"unknown clock: {clock}")
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO step_marks (session_id, step_id, clock, wall_at, mono_ms)
                VALUES (?, ?, ?, ?, ?)
                """,
                (self.session_id, step_id, clock, utc_now(), self.mono_ms()),
            )

    def end_step(self, step_id: int) -> None:
        self.mark(step_id, "step_end")

    def model_call(
        self,
        step_id: int,
        *,
        role: str,
        model_name: str,
        tokens_in: int,
        tokens_out: int,
        total_time_ms: int,
        cost_microdollars: int,
        time_to_first_token_ms: int | None = None,
        prompt: str | bytes | None = None,
        output: str | bytes | None = None,
    ) -> int:
        if role not in {"builder", "strong"}:
            raise ValueError(f"unknown model role: {role}")
        prompt_sha, prompt_path = self._maybe_blob(prompt, "text/plain")
        output_sha, output_path = self._maybe_blob(output, "text/plain")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO model_calls (
                    session_id, step_id, role, model_name, tokens_in, tokens_out,
                    time_to_first_token_ms, total_time_ms, cost_microdollars,
                    prompt_sha256, prompt_path, output_sha256, output_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    step_id,
                    role,
                    model_name,
                    tokens_in,
                    tokens_out,
                    time_to_first_token_ms,
                    total_time_ms,
                    cost_microdollars,
                    prompt_sha,
                    prompt_path,
                    output_sha,
                    output_path,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def tool_call(
        self,
        step_id: int,
        *,
        tool_name: str,
        command: str,
        duration_ms: int,
        output: str | bytes = "",
        exit_code: int | None = None,
        truncated: bool = False,
    ) -> int:
        data = _as_bytes(output)
        output_text = None
        output_sha = None
        output_path = None
        if len(data) > INLINE_LIMIT or isinstance(output, bytes):
            output_sha, output_path = self.store_blob(data, "application/octet-stream")
        else:
            output_text = data.decode("utf-8")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO tool_calls (
                    session_id, step_id, tool_name, command, exit_code, duration_ms,
                    output_bytes, truncated, output_text, output_sha256, output_path,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    step_id,
                    tool_name,
                    command,
                    exit_code,
                    duration_ms,
                    len(data),
                    1 if truncated else 0,
                    output_text,
                    output_sha,
                    output_path,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def build_test(
        self,
        task_id: str,
        *,
        kind: str,
        passed: bool,
        duration_ms: int,
        error_count: int,
        log_text: str | bytes | None = None,
    ) -> int:
        if kind not in {"build", "test"}:
            raise ValueError(f"unknown build/test kind: {kind}")
        log_sha, log_path = self._maybe_blob(log_text, "text/plain")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO builds_tests (
                    session_id, task_id, kind, passed, duration_ms, error_count,
                    log_sha256, log_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    task_id,
                    kind,
                    1 if passed else 0,
                    duration_ms,
                    error_count,
                    log_sha,
                    log_path,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def task_state(self, task_id: str, state: str, detail: str | None = None) -> int:
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO task_state (session_id, task_id, state, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (self.session_id, task_id, state, detail, utc_now()),
            )
            return int(cur.lastrowid)

    def screenshot(
        self,
        *,
        png_bytes: bytes,
        trigger: str,
        task_id: str | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> int:
        sha, rel_path = self.store_blob(png_bytes, "image/png")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO screenshots (
                    session_id, task_id, trigger, sha256, rel_path, width, height, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    task_id,
                    trigger,
                    sha,
                    rel_path,
                    width,
                    height,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def compaction(
        self,
        summary_text: str,
        *,
        step_id: int | None = None,
        tokens_before: int | None = None,
        tokens_after: int | None = None,
    ) -> int:
        sha, rel_path = self.store_blob(summary_text.encode("utf-8"), "text/plain")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO compactions (
                    session_id, step_id, summary_sha256, summary_path,
                    tokens_before, tokens_after, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    step_id,
                    sha,
                    rel_path,
                    tokens_before,
                    tokens_after,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def loop_hit(
        self,
        kind: str,
        *,
        step_id: int | None = None,
        detail: str | None = None,
    ) -> int:
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO loop_hits (session_id, step_id, kind, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (self.session_id, step_id, kind, detail, utc_now()),
            )
            return int(cur.lastrowid)

    def escalation(
        self,
        *,
        reason: str,
        strong_model_name: str,
        cost_microdollars: int,
        task_id: str | None = None,
        tokens_in: int | None = None,
        tokens_out: int | None = None,
    ) -> int:
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO escalations (
                    session_id, task_id, reason, strong_model_name,
                    tokens_in, tokens_out, cost_microdollars, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    task_id,
                    reason,
                    strong_model_name,
                    tokens_in,
                    tokens_out,
                    cost_microdollars,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def exam_result(
        self,
        *,
        check_id: str,
        passed: bool,
        task_id: str | None = None,
        score: float | None = None,
        detail: str | None = None,
        evidence: str | bytes | None = None,
    ) -> int:
        evidence_sha, evidence_path = self._maybe_blob(evidence, "application/octet-stream")
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO exam_results (
                    session_id, check_id, task_id, passed, score, detail,
                    evidence_sha256, evidence_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    self.session_id,
                    check_id,
                    task_id,
                    1 if passed else 0,
                    score,
                    detail,
                    evidence_sha,
                    evidence_path,
                    utc_now(),
                ),
            )
            return int(cur.lastrowid)

    def end_run(self, reason: str) -> None:
        if reason not in END_REASONS:
            raise ValueError(f"unknown end reason: {reason}")
        with self.conn:
            self.conn.execute(
                "UPDATE run SET ended_at = ?, end_reason = ?",
                (utc_now(), reason),
            )

    def store_blob(self, data: bytes, media_type: str) -> tuple[str, str]:
        digest = sha256_bytes(data)
        rel_path = f"blobs/{digest}"
        dest = self.blobs_dir / digest
        if not dest.is_file():
            tmp = self.blobs_dir / f".tmp-{uuid.uuid4().hex}"
            with open(tmp, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, dest)
            _fsync_dir(self.blobs_dir)
        with self.conn:
            self.conn.execute(
                """
                INSERT OR IGNORE INTO blobs (
                    sha256, session_id, rel_path, bytes, media_type, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (digest, self.session_id, rel_path, len(data), media_type, utc_now()),
            )
        return digest, rel_path

    def _maybe_blob(
        self, payload: str | bytes | None, media_type: str
    ) -> tuple[str | None, str | None]:
        if payload is None:
            return None, None
        data = _as_bytes(payload)
        if len(data) <= INLINE_LIMIT and isinstance(payload, str):
            return None, None
        return self.store_blob(data, media_type)

    def _insert_run(self, run_id: str, fields: dict[str, Any]) -> None:
        missing = [name for name in RUN_FIELDS if name not in fields]
        if missing:
            raise ValueError("missing run fields: " + ", ".join(missing))
        if fields["spec_source"] not in SPEC_SOURCES:
            raise ValueError(f"unknown spec_source: {fields['spec_source']}")
        config_json = fields["config_json"]
        if not isinstance(config_json, str):
            config_json = json.dumps(config_json, sort_keys=True, separators=(",", ":"))
        values = {
            "run_id": run_id,
            "schema_version": SCHEMA_VERSION,
            "started_at": utc_now(),
            **{name: fields[name] for name in RUN_FIELDS},
            "config_json": config_json,
            "escalation_allowed": 1 if fields["escalation_allowed"] else 0,
            "web_allowed": 1 if fields["web_allowed"] else 0,
        }
        columns = ", ".join(values)
        placeholders = ", ".join(":" + name for name in values)
        with self.conn:
            self.conn.execute(
                f"INSERT INTO run ({columns}) VALUES ({placeholders})",
                values,
            )

    def _start_session(self) -> None:
        started = utc_now()
        mono_base = time.monotonic()
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO sessions (started_at, mono_base) VALUES (?, ?)",
                (started, mono_base),
            )
            self.session_id = int(cur.lastrowid)
            self.mono_base = mono_base


def _connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn
