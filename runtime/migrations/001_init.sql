-- TASK-012 第一阶段：运行时持久化基础表
-- 本脚本由 MigrationRunner 在显式事务中执行，不得包含 BEGIN / COMMIT / ROLLBACK。

CREATE TABLE schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE tasks (
    task_id                TEXT PRIMARY KEY,
    goal                   TEXT NOT NULL,
    plan_json              TEXT NOT NULL,
    status                 TEXT NOT NULL CHECK (status IN (
                               'pending',
                               'running',
                               'waiting_approval',
                               'approved',
                               'manual_review',
                               'success',
                               'partial',
                               'failed',
                               'denied'
                           )),
    next_step_index        INTEGER NOT NULL DEFAULT 0
                           CHECK (next_step_index >= 0),
    paused_step_id         TEXT NOT NULL DEFAULT '',
    paused_logical_call_id TEXT NOT NULL DEFAULT '',
    approval_request_id    TEXT NOT NULL DEFAULT '',
    error                  TEXT,
    version                INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at             TEXT NOT NULL,
    updated_at             TEXT NOT NULL
);

CREATE TABLE task_steps (
    task_id     TEXT NOT NULL,
    step_index  INTEGER NOT NULL,
    step_id     TEXT NOT NULL,
    skill_name  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN (
                    'pending',
                    'running',
                    'waiting_approval',
                    'success',
                    'failed',
                    'skipped'
                )),
    result_json TEXT,
    error       TEXT,
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (task_id, step_index),
    UNIQUE (task_id, step_id),
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);

CREATE TABLE task_leases (
    task_id          TEXT PRIMARY KEY,
    owner_id         TEXT NOT NULL,
    fencing_token    INTEGER NOT NULL CHECK (fencing_token >= 1),
    acquired_at      TEXT NOT NULL,
    lease_expires_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id) ON DELETE CASCADE
);

CREATE TABLE audit_events (
    sequence     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id     TEXT NOT NULL UNIQUE,
    event_type   TEXT NOT NULL,
    task_id      TEXT NOT NULL DEFAULT '',
    step_id      TEXT NOT NULL DEFAULT '',
    request_id   TEXT NOT NULL DEFAULT '',
    grant_ref    TEXT NOT NULL DEFAULT '',
    execution_id TEXT NOT NULL DEFAULT '',
    tool_name    TEXT NOT NULL DEFAULT '',
    risk_level   TEXT NOT NULL DEFAULT '',
    actor        TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT '',
    error        TEXT,
    created_at   TEXT NOT NULL
);

CREATE INDEX idx_tasks_status
    ON tasks(status);

CREATE INDEX idx_task_steps_status
    ON task_steps(task_id, status);

CREATE INDEX idx_audit_events_task
    ON audit_events(task_id, sequence);

CREATE INDEX idx_audit_events_type
    ON audit_events(event_type, sequence);

INSERT OR REPLACE INTO schema_meta(key, value)
VALUES ('schema_version', '1');
