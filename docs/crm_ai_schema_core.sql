-- WireTech CRM — core schema excerpt for AI integration (PostgreSQL)
-- Source of truth: backend/models/orm.py + Alembic. This is a readable subset, not a full migrate script.
-- DO NOT grant AI SELECT on users.password_hash or sessions.

CREATE TABLE departments (
    id UUID PRIMARY KEY,
    code VARCHAR(32) UNIQUE NOT NULL,
    name VARCHAR(128) NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE users (
    id UUID PRIMARY KEY,
    login VARCHAR(64) UNIQUE NOT NULL,
    password_hash VARCHAR(256) NOT NULL, -- NEVER expose to AI
    display_name VARCHAR(128) NOT NULL,
    first_name VARCHAR(64),
    last_name VARCHAR(64),
    role VARCHAR(32) NOT NULL DEFAULT 'employee', -- employee|head|management|admin
    department_id UUID REFERENCES departments(id),
    position_id UUID,
    is_active BOOLEAN NOT NULL DEFAULT true,
    job_title VARCHAR(128),
    email VARCHAR(256),
    email_notifications BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE department_heads (
    id UUID PRIMARY KEY,
    department_id UUID NOT NULL REFERENCES departments(id),
    user_id UUID NOT NULL REFERENCES users(id),
    UNIQUE (department_id, user_id)
);

CREATE TABLE request_types (
    id UUID PRIMARY KEY,
    code VARCHAR(64) UNIQUE NOT NULL,
    name VARCHAR(256) NOT NULL,
    target_department_id UUID REFERENCES departments(id),
    form_schema_json JSONB DEFAULT '{}',
    schema_version INT NOT NULL DEFAULT 1,
    default_sla_hours INT DEFAULT 8,
    is_active BOOLEAN DEFAULT true
);

CREATE TABLE requests (
    id UUID PRIMARY KEY,
    number VARCHAR(32) UNIQUE NOT NULL,
    type_id UUID NOT NULL REFERENCES request_types(id),
    title VARCHAR(512) NOT NULL,
    description TEXT DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'draft',
    -- draft|submitted|accepted|assigned|in_progress|review|revision|completed|rejected|closed
    priority VARCHAR(16) DEFAULT 'normal', -- low|normal|high|urgent|critical
    initiator_id UUID NOT NULL REFERENCES users(id),
    target_department_id UUID NOT NULL REFERENCES departments(id),
    assignment_scope VARCHAR(16) NOT NULL DEFAULT 'department',
    head_id UUID REFERENCES users(id),
    assignee_id UUID REFERENCES users(id),
    due_at TIMESTAMPTZ,
    sla_deadline_at TIMESTAMPTZ,
    sla_started_at TIMESTAMPTZ,
    overdue BOOLEAN DEFAULT false,
    escalated BOOLEAN DEFAULT false,
    form_data_json JSONB DEFAULT '{}',
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    closed_at TIMESTAMPTZ
);

CREATE INDEX idx_requests_status ON requests(status);
CREATE INDEX idx_requests_assignee ON requests(assignee_id, status);
CREATE INDEX idx_requests_dept ON requests(target_department_id, status);

CREATE TABLE request_comments (
    id UUID PRIMARY KEY,
    request_id UUID NOT NULL REFERENCES requests(id),
    author_id UUID NOT NULL REFERENCES users(id),
    body TEXT NOT NULL,
    is_system BOOLEAN DEFAULT false,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE request_attachments (
    id UUID PRIMARY KEY,
    request_id UUID NOT NULL REFERENCES requests(id),
    filename VARCHAR(512) NOT NULL,
    stored_path VARCHAR(1024) NOT NULL, -- internal filesystem path — do not return to AI
    mime VARCHAR(128) DEFAULT 'application/octet-stream',
    size INT DEFAULT 0,
    uploaded_by UUID NOT NULL REFERENCES users(id),
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE request_status_history (
    id UUID PRIMARY KEY,
    request_id UUID NOT NULL REFERENCES requests(id),
    from_status VARCHAR(32),
    to_status VARCHAR(32) NOT NULL,
    actor_id UUID NOT NULL REFERENCES users(id),
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE sla_rules (
    id UUID PRIMARY KEY,
    request_type_id UUID REFERENCES request_types(id),
    status VARCHAR(32),
    limit_hours INT NOT NULL,
    warning_pct INT DEFAULT 75,
    escalation_pct INT DEFAULT 150,
    escalate_to_role VARCHAR(32) DEFAULT 'management'
);

-- PR (закуп)
CREATE TABLE purchase_requisitions (
    id UUID PRIMARY KEY,
    number VARCHAR(32) UNIQUE NOT NULL,
    request_no VARCHAR(64),
    cost_code VARCHAR(64),
    creator_id UUID NOT NULL REFERENCES users(id),
    direct_manager_id UUID REFERENCES users(id),
    request_reason TEXT,
    urgency_days INT,
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    -- draft|in_approval|revision|rejected|approved|closed
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE purchase_requisition_lines (
    id UUID PRIMARY KEY,
    requisition_id UUID NOT NULL REFERENCES purchase_requisitions(id) ON DELETE CASCADE,
    sort_order INT NOT NULL DEFAULT 0,
    item_name VARCHAR(512) NOT NULL,
    specification TEXT NOT NULL DEFAULT '',
    unit VARCHAR(64) NOT NULL DEFAULT '',
    quantity VARCHAR(64) NOT NULL DEFAULT '',
    logistics_status VARCHAR(32),
    logistics_assignee_id UUID REFERENCES users(id)
);

-- Закупщик PR: assignee approval_tasks where step_key = 'procurement'
CREATE TABLE approval_tasks (
    id UUID PRIMARY KEY,
    -- ... instance linkage omitted; see full ORM
    step_key VARCHAR(64),
    status VARCHAR(32),
    assignee_id UUID REFERENCES users(id),
    decision VARCHAR(32)
);

-- Example AI-safe view (illustrative — create in DB when enabling option A)
-- CREATE VIEW v_ai_users AS
--   SELECT id, display_name, first_name, last_name, role, department_id, job_title, is_active
--   FROM users WHERE is_active;
