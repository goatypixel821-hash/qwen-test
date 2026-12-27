"""Turn one or more run.db files into summary JSON and CSV.

Stdlib only. Six clocks are computed from insert-only step_marks.
A run with empty ended_at is reported as killed. Rental cost is
box_hourly_microdollars times wall hours. API cost is the sum of
model_calls.cost_microdollars. Both count toward dollar_cap.
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any


CLOCK_PAIRS = (
    ("observe", "prev_step_end", "prompt_built"),
    ("queue", "prompt_built", "request_sent"),
    ("first_token", "request_sent", "first_token"),
    ("generate", "first_token", "last_token"),
    ("tool", "tool_start", "tool_end"),
    ("wrap", "tool_end", "step_end"),
)
CSV_FIELDS = (
    "run_id",
    "spec_source",
    "model_name",
    "harness_version",
    "image_digest",
    "pack_sha256",
    "gpu_name",
    "end_reason",
    "wall_time_s",
    "tokens_in",
    "tokens_out",
    "model_calls",
    "rental_cost_microdollars",
    "api_cost_microdollars",
    "total_cost_microdollars",
    "tasks_started",
    "tasks_verified_done",
    "failed_tries",
    "gave_up",
    "builds_passed",
    "builds_failed",
    "tests_passed",
    "tests_failed",
    "escalations",
    "loop_hits",
    "compactions",
    "sessions",
    "observe_median_ms",
    "observe_max_ms",
    "queue_median_ms",
    "queue_max_ms",
    "first_token_median_ms",
    "first_token_max_ms",
    "generate_median_ms",
    "generate_max_ms",
    "tool_median_ms",
    "tool_max_ms",
    "wrap_median_ms",
    "wrap_max_ms",
)


def parse_utc(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)


def connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def last_wall_time(conn: sqlite3.Connection, started_at: str) -> str:
    stamps = [started_at]
    queries = (
        "SELECT started_at AS t FROM sessions",
        "SELECT started_at AS t FROM steps",
        "SELECT wall_at AS t FROM step_marks",
        "SELECT created_at AS t FROM model_calls",
        "SELECT created_at AS t FROM tool_calls",
        "SELECT created_at AS t FROM builds_tests",
        "SELECT created_at AS t FROM task_state",
        "SELECT created_at AS t FROM screenshots",
        "SELECT created_at AS t FROM compactions",
        "SELECT created_at AS t FROM loop_hits",
        "SELECT created_at AS t FROM escalations",
        "SELECT created_at AS t FROM exam_results",
        "SELECT created_at AS t FROM blobs",
    )
    for sql in queries:
        for row in conn.execute(sql):
            if row["t"]:
                stamps.append(row["t"])
    return max(stamps)


def count_where(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> int:
    row = conn.execute(sql, params).fetchone()
    return int(row[0])


def step_clocks(conn: sqlite3.Connection) -> dict[str, list[int]]:
    clocks: dict[str, list[int]] = {name: [] for name, _, _ in CLOCK_PAIRS}
    steps = list(
        conn.execute(
            "SELECT step_id, session_id, started_at FROM steps ORDER BY step_id"
        )
    )
    marks_by_step: dict[int, dict[str, sqlite3.Row]] = {}
    for row in conn.execute(
        "SELECT step_id, session_id, clock, wall_at, mono_ms FROM step_marks"
    ):
        marks_by_step.setdefault(int(row["step_id"]), {})[row["clock"]] = row

    prev_end_by_session: dict[int, int] = {}
    for step in steps:
        step_id = int(step["step_id"])
        session_id = int(step["session_id"])
        marks = marks_by_step.get(step_id, {})
        prev_end = prev_end_by_session.get(session_id, 0)
        points = {"prev_step_end": prev_end}
        same_session = True
        for clock, row in marks.items():
            if int(row["session_id"]) != session_id:
                same_session = False
                break
            points[clock] = int(row["mono_ms"])
        if same_session:
            for name, start_key, end_key in CLOCK_PAIRS:
                if start_key in points and end_key in points:
                    clocks[name].append(points[end_key] - points[start_key])
            if "tool_end" not in points and "last_token" in points and "step_end" in points:
                clocks["wrap"].append(points["step_end"] - points["last_token"])
        if "step_end" in marks and int(marks["step_end"]["session_id"]) == session_id:
            prev_end_by_session[session_id] = int(marks["step_end"]["mono_ms"])
    return clocks


def summarize_clocks(clocks: dict[str, list[int]]) -> dict[str, int | None]:
    out: dict[str, int | None] = {}
    for name, values in clocks.items():
        if values:
            out[f"{name}_median_ms"] = int(median(values))
            out[f"{name}_max_ms"] = max(values)
        else:
            out[f"{name}_median_ms"] = None
            out[f"{name}_max_ms"] = None
    return out


def summarize_db(db_path: Path) -> dict[str, Any]:
    conn = connect(db_path)
    try:
        run = conn.execute("SELECT * FROM run").fetchone()
        if run is None:
            raise RuntimeError(f"no run row in {db_path}")
        ended_at = run["ended_at"]
        end_reason = run["end_reason"]
        finish_at = ended_at if ended_at else last_wall_time(conn, run["started_at"])
        if not ended_at:
            end_reason = "killed"
        wall_time_s = (parse_utc(finish_at) - parse_utc(run["started_at"])).total_seconds()
        rental = int(round(run["box_hourly_microdollars"] * (wall_time_s / 3600.0)))
        api = count_where(conn, "SELECT COALESCE(SUM(cost_microdollars), 0) FROM model_calls")
        tokens_in = count_where(conn, "SELECT COALESCE(SUM(tokens_in), 0) FROM model_calls")
        tokens_out = count_where(conn, "SELECT COALESCE(SUM(tokens_out), 0) FROM model_calls")
        summary = {
            "run_id": run["run_id"],
            "spec_source": run["spec_source"],
            "escalation_allowed": run["escalation_allowed"],
            "web_allowed": run["web_allowed"],
            "model_name": run["model_name"],
            "harness_version": run["harness_version"],
            "image_digest": run["image_digest"],
            "pack_sha256": run["pack_sha256"],
            "gpu_name": run["gpu_name"],
            "llama_cpp_commit": run["llama_cpp_commit"],
            "quant": run["quant"],
            "end_reason": end_reason,
            "started_at": run["started_at"],
            "ended_at": ended_at,
            "wall_time_s": wall_time_s,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "model_calls": count_where(conn, "SELECT COUNT(*) FROM model_calls"),
            "builder_calls": count_where(
                conn, "SELECT COUNT(*) FROM model_calls WHERE role = 'builder'"
            ),
            "strong_calls": count_where(
                conn, "SELECT COUNT(*) FROM model_calls WHERE role = 'strong'"
            ),
            "rental_cost_microdollars": rental,
            "api_cost_microdollars": api,
            "total_cost_microdollars": rental + api,
            "dollar_cap": run["dollar_cap"],
            "hour_cap": run["hour_cap"],
            "tasks_started": count_where(
                conn, "SELECT COUNT(*) FROM task_state WHERE state = 'started'"
            ),
            "tasks_verified_done": count_where(
                conn, "SELECT COUNT(*) FROM task_state WHERE state = 'verified_done'"
            ),
            "failed_tries": count_where(
                conn, "SELECT COUNT(*) FROM task_state WHERE state = 'failed_try'"
            ),
            "gave_up": count_where(
                conn, "SELECT COUNT(*) FROM task_state WHERE state = 'gave_up'"
            ),
            "builds_passed": count_where(
                conn,
                "SELECT COUNT(*) FROM builds_tests WHERE kind = 'build' AND passed = 1",
            ),
            "builds_failed": count_where(
                conn,
                "SELECT COUNT(*) FROM builds_tests WHERE kind = 'build' AND passed = 0",
            ),
            "tests_passed": count_where(
                conn,
                "SELECT COUNT(*) FROM builds_tests WHERE kind = 'test' AND passed = 1",
            ),
            "tests_failed": count_where(
                conn,
                "SELECT COUNT(*) FROM builds_tests WHERE kind = 'test' AND passed = 0",
            ),
            "escalations": count_where(conn, "SELECT COUNT(*) FROM escalations"),
            "loop_hits": count_where(conn, "SELECT COUNT(*) FROM loop_hits"),
            "compactions": count_where(conn, "SELECT COUNT(*) FROM compactions"),
            "sessions": count_where(conn, "SELECT COUNT(*) FROM sessions"),
            "exam_passed": count_where(
                conn, "SELECT COUNT(*) FROM exam_results WHERE passed = 1"
            ),
            "exam_failed": count_where(
                conn, "SELECT COUNT(*) FROM exam_results WHERE passed = 0"
            ),
        }
        summary.update(summarize_clocks(step_clocks(conn)))
        return summary
    finally:
        conn.close()


def write_json(path: Path, summaries: list[dict[str, Any]]) -> None:
    path.write_text(json.dumps(summaries, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path: Path, summaries: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in summaries:
            writer.writerow(row)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Export harness run summaries")
    parser.add_argument("run_dbs", nargs="+", help="paths to run.db files")
    parser.add_argument("--json", dest="json_path", required=True)
    parser.add_argument("--csv", dest="csv_path", required=True)
    args = parser.parse_args(argv)
    summaries = [summarize_db(Path(path)) for path in args.run_dbs]
    write_json(Path(args.json_path), summaries)
    write_csv(Path(args.csv_path), summaries)


if __name__ == "__main__":
    main()
