-- =========================================================================
-- Home Appliance Repair Voice AI Agent — PostgreSQL Schema
-- Stores structured, transactional, relational operational state.
-- Double-booking prevention is enforced at the database layer via
-- UNIQUE constraint on final_schedule and partial UNIQUE index on visits.
-- =========================================================================

CREATE TABLE IF NOT EXISTS customers (
    customer_id      VARCHAR(32) PRIMARY KEY,
    name             VARCHAR(120) NOT NULL,
    phone            VARCHAR(32) NOT NULL UNIQUE,
    language         VARCHAR(16) NOT NULL DEFAULT 'en'
                     CHECK (language IN ('en', 'hi', 'hinglish')),
    address          TEXT NOT NULL,
    do_not_call      BOOLEAN NOT NULL DEFAULT FALSE,
    dnd_updated_at   TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS technicians (
    technician_id    VARCHAR(32) PRIMARY KEY,
    name             VARCHAR(120) NOT NULL,
    phone            VARCHAR(32) NOT NULL UNIQUE,
    zone             VARCHAR(80) NOT NULL,
    skills           TEXT[] NOT NULL,
    active           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id                VARCHAR(32) PRIMARY KEY,
    service_date            DATE NOT NULL,
    customer_id             VARCHAR(32) NOT NULL REFERENCES customers(customer_id),
    appliance_type          VARCHAR(64) NOT NULL,
    scheduled_slot          VARCHAR(32) NOT NULL
                            CHECK (scheduled_slot IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')),
    assigned_technician_id  VARCHAR(32) REFERENCES technicians(technician_id),
    status                  VARCHAR(40) NOT NULL DEFAULT 'scheduled'
                            CHECK (status IN (
                                'scheduled',
                                'confirmed',
                                'cancelled',
                                'cancelled_retracted',
                                'reschedule_requested',
                                'no_answer_retry',
                                'wrong_key_retry',
                                'human_handoff',
                                'escalated_urgent',
                                'dnd_opt_out'
                            )),
    issue_summary           TEXT,
    address_landmark        TEXT,
    notes                   TEXT,
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Prevent two active visits from holding the same technician + date + slot.
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_visit_tech_slot
    ON visits (service_date, assigned_technician_id, scheduled_slot)
    WHERE assigned_technician_id IS NOT NULL
      AND status IN ('scheduled', 'confirmed', 'wrong_key_retry', 'no_answer_retry', 'escalated_urgent', 'human_handoff');

CREATE TABLE IF NOT EXISTS waiting_list (
    waitlist_id      VARCHAR(32) PRIMARY KEY,
    service_date     DATE NOT NULL,
    customer_id      VARCHAR(32) NOT NULL REFERENCES customers(customer_id),
    appliance_type   VARCHAR(64) NOT NULL,
    issue_summary    TEXT NOT NULL,
    landmark         TEXT NOT NULL,
    preferred_slot   VARCHAR(32) NOT NULL
                     CHECK (preferred_slot IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')),
    flexible_slots   TEXT[] NOT NULL DEFAULT '{}',
    priority         INTEGER NOT NULL DEFAULT 100,
    status           VARCHAR(32) NOT NULL DEFAULT 'waiting'
                     CHECK (status IN ('waiting', 'promoted', 'expired', 'declined')),
    assigned_slot    VARCHAR(32),
    assigned_tech_id VARCHAR(32) REFERENCES technicians(technician_id),
    reason           TEXT,
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS call_responses (
    response_id      BIGSERIAL PRIMARY KEY,
    call_id          VARCHAR(64) NOT NULL UNIQUE,
    visit_id         VARCHAR(32) NOT NULL REFERENCES visits(visit_id),
    customer_id      VARCHAR(32) NOT NULL REFERENCES customers(customer_id),
    answered         BOOLEAN NOT NULL,
    raw_dtmf_input   VARCHAR(32),
    call_outcome     VARCHAR(32) NOT NULL
                     CHECK (call_outcome IN ('confirmed', 'cancelled', 'reschedule', 'wrong_key', 'no_answer', 'dnd_opt_out')),
    attempt_number   INTEGER NOT NULL DEFAULT 1,
    agent_reply      TEXT NOT NULL,
    mongo_log_ref    VARCHAR(64),
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS final_schedule (
    schedule_id      BIGSERIAL PRIMARY KEY,
    service_date     DATE NOT NULL,
    technician_id    VARCHAR(32) NOT NULL REFERENCES technicians(technician_id),
    time_slot        VARCHAR(32) NOT NULL
                     CHECK (time_slot IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')),
    visit_id         VARCHAR(32) REFERENCES visits(visit_id),
    waitlist_id      VARCHAR(32) REFERENCES waiting_list(waitlist_id),
    customer_id      VARCHAR(32) NOT NULL REFERENCES customers(customer_id),
    appliance_type   VARCHAR(64) NOT NULL,
    entry_type       VARCHAR(32) NOT NULL
                     CHECK (entry_type IN ('confirmed', 'waitlist_promoted', 'safety_hold', 'retry_hold')),
    decision_reason  TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    -- HARD GUARANTEE: The same technician slot CANNOT be booked twice.
    CONSTRAINT uq_final_schedule_tech_slot UNIQUE (service_date, technician_id, time_slot),

    -- Each row must belong to either an original visit OR a promoted waiting-list entry.
    CONSTRAINT chk_visit_or_waitlist CHECK (
        (visit_id IS NOT NULL AND waitlist_id IS NULL) OR
        (visit_id IS NULL AND waitlist_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_visits_date_status ON visits (service_date, status);
CREATE INDEX IF NOT EXISTS idx_waiting_list_date_priority ON waiting_list (service_date, status, priority);
CREATE INDEX IF NOT EXISTS idx_call_responses_visit ON call_responses (visit_id);
CREATE INDEX IF NOT EXISTS idx_final_schedule_date_tech ON final_schedule (service_date, technician_id, time_slot);
