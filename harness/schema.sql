-- Frozen run-logger schema. Event tables are insert-only.
-- Timestamps for one agent step live in step_marks, not in steps.

PRAGMA foreign_keys = ON;

CREATE TABLE run (
    run_id                     TEXT PRIMARY KEY,
    schema_version             INTEGER NOT NULL,
    spec_source                TEXT NOT NULL CHECK (spec_source IN ('brief_only', 'qwen_spec', 'opus_spec')),
    escalation_allowed         INTEGER NOT NULL CHECK (escalation_allowed IN (0, 1)),
    web_allowed                INTEGER NOT NULL CHECK (web_allowed IN (0, 1)),
    brief_sha256               TEXT NOT NULL,
    spec_sha256                TEXT,
    model_name                 TEXT NOT NULL,
    model_file_sha256          TEXT NOT NULL,
    harness_version            TEXT NOT NULL,
    image_digest               TEXT NOT NULL,
    pack_sha256                TEXT NOT NULL,
    llama_cpp_commit           TEXT NOT NULL,
    quant                      TEXT NOT NULL,
    mmproj_sha256              TEXT NOT NULL,
    context_tokens             INTEGER NOT NULL,
    temperature                REAL NOT NULL,
    top_p                      REAL NOT NULL,
    seed                       INTEGER NOT NULL,
    config_json                TEXT NOT NULL,
    box_hourly_microdollars    INTEGER NOT NULL,
    gpu_name                   TEXT NOT NULL,
    hour_cap                   REAL NOT NULL,
    dollar_cap                 REAL NOT NULL,
    started_at                 TEXT NOT NULL,
    ended_at                   TEXT,
    end_reason                 TEXT CHECK (
        end_reason IS NULL OR end_reason IN (
            'completed',
            'hour_cap',
            'dollar_cap',
            'killed',
            'error',
            'gave_up'
        )
    ),
    CHECK (
        (spec_source = 'brief_only' AND spec_sha256 IS NULL)
        OR (spec_source != 'brief_only' AND spec_sha256 IS NOT NULL)
    )
);

CREATE TABLE sessions (
    session_id  INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    mono_base   REAL NOT NULL
);

CREATE TABLE blobs (
    sha256      TEXT PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    rel_path    TEXT NOT NULL,
    bytes       INTEGER NOT NULL,
    media_type  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE steps (
    step_id     INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    task_id     TEXT,
    started_at  TEXT NOT NULL
);

CREATE TABLE step_marks (
    mark_id     INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    step_id     INTEGER NOT NULL REFERENCES steps(step_id),
    clock       TEXT NOT NULL CHECK (clock IN (
        'prompt_built',
        'request_sent',
        'first_token',
        'last_token',
        'tool_start',
        'tool_end',
        'step_end'
    )),
    wall_at     TEXT NOT NULL,
    mono_ms     INTEGER NOT NULL,
    UNIQUE (step_id, clock)
);

CREATE TABLE model_calls (
    call_id                   INTEGER PRIMARY KEY,
    session_id                INTEGER NOT NULL REFERENCES sessions(session_id),
    step_id                   INTEGER NOT NULL REFERENCES steps(step_id),
    role                      TEXT NOT NULL CHECK (role IN ('builder', 'strong')),
    model_name                TEXT NOT NULL,
    tokens_in                 INTEGER NOT NULL,
    tokens_out                INTEGER NOT NULL,
    time_to_first_token_ms    INTEGER,
    total_time_ms             INTEGER NOT NULL,
    cost_microdollars         INTEGER NOT NULL,
    prompt_sha256             TEXT,
    prompt_path               TEXT,
    output_sha256             TEXT,
    output_path               TEXT,
    created_at                TEXT NOT NULL
);

CREATE TABLE tool_calls (
    call_id         INTEGER PRIMARY KEY,
    session_id      INTEGER NOT NULL REFERENCES sessions(session_id),
    step_id         INTEGER NOT NULL REFERENCES steps(step_id),
    tool_name       TEXT NOT NULL,
    command         TEXT NOT NULL,
    exit_code       INTEGER,
    duration_ms     INTEGER NOT NULL,
    output_bytes    INTEGER NOT NULL,
    truncated       INTEGER NOT NULL CHECK (truncated IN (0, 1)),
    output_text     TEXT,
    output_sha256   TEXT,
    output_path     TEXT,
    created_at      TEXT NOT NULL
);

CREATE TABLE builds_tests (
    event_id      INTEGER PRIMARY KEY,
    session_id    INTEGER NOT NULL REFERENCES sessions(session_id),
    task_id       TEXT NOT NULL,
    kind          TEXT NOT NULL CHECK (kind IN ('build', 'test')),
    passed        INTEGER NOT NULL CHECK (passed IN (0, 1)),
    duration_ms   INTEGER NOT NULL,
    error_count   INTEGER NOT NULL,
    log_sha256    TEXT,
    log_path      TEXT,
    created_at    TEXT NOT NULL
);

CREATE TABLE task_state (
    event_id    INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    task_id     TEXT NOT NULL,
    state       TEXT NOT NULL CHECK (state IN (
        'started',
        'claimed_done',
        'verified_done',
        'failed_try',
        'gave_up'
    )),
    detail      TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE screenshots (
    shot_id     INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    task_id     TEXT,
    trigger     TEXT NOT NULL,
    sha256      TEXT NOT NULL REFERENCES blobs(sha256),
    rel_path    TEXT NOT NULL,
    width       INTEGER,
    height      INTEGER,
    created_at  TEXT NOT NULL
);

CREATE TABLE compactions (
    compact_id     INTEGER PRIMARY KEY,
    session_id     INTEGER NOT NULL REFERENCES sessions(session_id),
    step_id        INTEGER REFERENCES steps(step_id),
    summary_sha256 TEXT NOT NULL,
    summary_path   TEXT NOT NULL,
    tokens_before  INTEGER,
    tokens_after   INTEGER,
    created_at     TEXT NOT NULL
);

CREATE TABLE loop_hits (
    hit_id      INTEGER PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id),
    step_id     INTEGER REFERENCES steps(step_id),
    kind        TEXT NOT NULL,
    detail      TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE escalations (
    escalation_id     INTEGER PRIMARY KEY,
    session_id        INTEGER NOT NULL REFERENCES sessions(session_id),
    task_id           TEXT,
    reason            TEXT NOT NULL,
    strong_model_name TEXT NOT NULL,
    tokens_in         INTEGER,
    tokens_out        INTEGER,
    cost_microdollars INTEGER NOT NULL,
    created_at        TEXT NOT NULL
);

CREATE TABLE exam_results (
    result_id      INTEGER PRIMARY KEY,
    session_id     INTEGER NOT NULL REFERENCES sessions(session_id),
    check_id       TEXT NOT NULL,
    task_id        TEXT,
    passed         INTEGER NOT NULL CHECK (passed IN (0, 1)),
    score          REAL,
    detail         TEXT,
    evidence_sha256 TEXT,
    evidence_path  TEXT,
    created_at     TEXT NOT NULL
);

CREATE TRIGGER run_no_delete
BEFORE DELETE ON run
BEGIN
    SELECT RAISE(ABORT, 'run is append-only');
END;

CREATE TRIGGER run_end_once
BEFORE UPDATE ON run
WHEN OLD.ended_at IS NOT NULL
  OR NEW.run_id IS NOT OLD.run_id
  OR NEW.schema_version IS NOT OLD.schema_version
  OR NEW.spec_source IS NOT OLD.spec_source
  OR NEW.escalation_allowed IS NOT OLD.escalation_allowed
  OR NEW.web_allowed IS NOT OLD.web_allowed
  OR NEW.brief_sha256 IS NOT OLD.brief_sha256
  OR NEW.spec_sha256 IS NOT OLD.spec_sha256
  OR NEW.model_name IS NOT OLD.model_name
  OR NEW.model_file_sha256 IS NOT OLD.model_file_sha256
  OR NEW.harness_version IS NOT OLD.harness_version
  OR NEW.image_digest IS NOT OLD.image_digest
  OR NEW.pack_sha256 IS NOT OLD.pack_sha256
  OR NEW.llama_cpp_commit IS NOT OLD.llama_cpp_commit
  OR NEW.quant IS NOT OLD.quant
  OR NEW.mmproj_sha256 IS NOT OLD.mmproj_sha256
  OR NEW.context_tokens IS NOT OLD.context_tokens
  OR NEW.temperature IS NOT OLD.temperature
  OR NEW.top_p IS NOT OLD.top_p
  OR NEW.seed IS NOT OLD.seed
  OR NEW.config_json IS NOT OLD.config_json
  OR NEW.box_hourly_microdollars IS NOT OLD.box_hourly_microdollars
  OR NEW.gpu_name IS NOT OLD.gpu_name
  OR NEW.hour_cap IS NOT OLD.hour_cap
  OR NEW.dollar_cap IS NOT OLD.dollar_cap
  OR NEW.started_at IS NOT OLD.started_at
  OR NEW.ended_at IS NULL
  OR NEW.end_reason IS NULL
BEGIN
    SELECT RAISE(ABORT, 'run row may only fill end fields once');
END;

CREATE TRIGGER sessions_no_update BEFORE UPDATE ON sessions BEGIN SELECT RAISE(ABORT, 'sessions is insert-only'); END;
CREATE TRIGGER sessions_no_delete BEFORE DELETE ON sessions BEGIN SELECT RAISE(ABORT, 'sessions is insert-only'); END;
CREATE TRIGGER blobs_no_update BEFORE UPDATE ON blobs BEGIN SELECT RAISE(ABORT, 'blobs is insert-only'); END;
CREATE TRIGGER blobs_no_delete BEFORE DELETE ON blobs BEGIN SELECT RAISE(ABORT, 'blobs is insert-only'); END;
CREATE TRIGGER steps_no_update BEFORE UPDATE ON steps BEGIN SELECT RAISE(ABORT, 'steps is insert-only'); END;
CREATE TRIGGER steps_no_delete BEFORE DELETE ON steps BEGIN SELECT RAISE(ABORT, 'steps is insert-only'); END;
CREATE TRIGGER step_marks_no_update BEFORE UPDATE ON step_marks BEGIN SELECT RAISE(ABORT, 'step_marks is insert-only'); END;
CREATE TRIGGER step_marks_no_delete BEFORE DELETE ON step_marks BEGIN SELECT RAISE(ABORT, 'step_marks is insert-only'); END;
CREATE TRIGGER model_calls_no_update BEFORE UPDATE ON model_calls BEGIN SELECT RAISE(ABORT, 'model_calls is insert-only'); END;
CREATE TRIGGER model_calls_no_delete BEFORE DELETE ON model_calls BEGIN SELECT RAISE(ABORT, 'model_calls is insert-only'); END;
CREATE TRIGGER tool_calls_no_update BEFORE UPDATE ON tool_calls BEGIN SELECT RAISE(ABORT, 'tool_calls is insert-only'); END;
CREATE TRIGGER tool_calls_no_delete BEFORE DELETE ON tool_calls BEGIN SELECT RAISE(ABORT, 'tool_calls is insert-only'); END;
CREATE TRIGGER builds_tests_no_update BEFORE UPDATE ON builds_tests BEGIN SELECT RAISE(ABORT, 'builds_tests is insert-only'); END;
CREATE TRIGGER builds_tests_no_delete BEFORE DELETE ON builds_tests BEGIN SELECT RAISE(ABORT, 'builds_tests is insert-only'); END;
CREATE TRIGGER task_state_no_update BEFORE UPDATE ON task_state BEGIN SELECT RAISE(ABORT, 'task_state is insert-only'); END;
CREATE TRIGGER task_state_no_delete BEFORE DELETE ON task_state BEGIN SELECT RAISE(ABORT, 'task_state is insert-only'); END;
CREATE TRIGGER screenshots_no_update BEFORE UPDATE ON screenshots BEGIN SELECT RAISE(ABORT, 'screenshots is insert-only'); END;
CREATE TRIGGER screenshots_no_delete BEFORE DELETE ON screenshots BEGIN SELECT RAISE(ABORT, 'screenshots is insert-only'); END;
CREATE TRIGGER compactions_no_update BEFORE UPDATE ON compactions BEGIN SELECT RAISE(ABORT, 'compactions is insert-only'); END;
CREATE TRIGGER compactions_no_delete BEFORE DELETE ON compactions BEGIN SELECT RAISE(ABORT, 'compactions is insert-only'); END;
CREATE TRIGGER loop_hits_no_update BEFORE UPDATE ON loop_hits BEGIN SELECT RAISE(ABORT, 'loop_hits is insert-only'); END;
CREATE TRIGGER loop_hits_no_delete BEFORE DELETE ON loop_hits BEGIN SELECT RAISE(ABORT, 'loop_hits is insert-only'); END;
CREATE TRIGGER escalations_no_update BEFORE UPDATE ON escalations BEGIN SELECT RAISE(ABORT, 'escalations is insert-only'); END;
CREATE TRIGGER escalations_no_delete BEFORE DELETE ON escalations BEGIN SELECT RAISE(ABORT, 'escalations is insert-only'); END;
CREATE TRIGGER exam_results_no_update BEFORE UPDATE ON exam_results BEGIN SELECT RAISE(ABORT, 'exam_results is insert-only'); END;
CREATE TRIGGER exam_results_no_delete BEFORE DELETE ON exam_results BEGIN SELECT RAISE(ABORT, 'exam_results is insert-only'); END;
