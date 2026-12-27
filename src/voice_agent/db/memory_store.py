"""Zero-setup local stores mirroring PostgreSQL UNIQUE constraints and MongoDB collections.

Used strictly when DB_BACKEND=memory (default for offline tests before Docker is started).
Switch DB_BACKEND=postgres_mongo to run against real PostgreSQL 16 + MongoDB 7 via docker-compose.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from voice_agent.db.base import DocumentStore, DuplicateSlotError, RelationalStore
from voice_agent.schemas import VALID_TIME_SLOTS

ACTIVE_HOLD_STATUSES = (
    "scheduled",
    "confirmed",
    "wrong_key_retry",
    "no_answer_retry",
    "escalated_urgent",
    "human_handoff",
)

SQLITE_MIRROR_SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    customer_id    TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    phone          TEXT NOT NULL UNIQUE,
    language       TEXT NOT NULL DEFAULT 'en',
    address        TEXT NOT NULL,
    do_not_call    INTEGER NOT NULL DEFAULT 0,
    dnd_updated_at TEXT
);

CREATE TABLE IF NOT EXISTS technicians (
    technician_id  TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    phone          TEXT NOT NULL UNIQUE,
    zone           TEXT NOT NULL,
    skills_json    TEXT NOT NULL,
    active         INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS visits (
    visit_id               TEXT PRIMARY KEY,
    service_date           TEXT NOT NULL,
    customer_id            TEXT NOT NULL REFERENCES customers(customer_id),
    appliance_type         TEXT NOT NULL,
    scheduled_slot         TEXT NOT NULL,
    assigned_technician_id TEXT REFERENCES technicians(technician_id),
    status                 TEXT NOT NULL DEFAULT 'scheduled',
    issue_summary          TEXT,
    address_landmark       TEXT,
    notes                  TEXT,
    updated_at             TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_active_visit_tech_slot
    ON visits (service_date, assigned_technician_id, scheduled_slot)
    WHERE assigned_technician_id IS NOT NULL
      AND status IN ('scheduled', 'confirmed', 'wrong_key_retry', 'no_answer_retry', 'escalated_urgent', 'human_handoff');

CREATE TABLE IF NOT EXISTS waiting_list (
    waitlist_id      TEXT PRIMARY KEY,
    service_date     TEXT NOT NULL,
    customer_id      TEXT NOT NULL REFERENCES customers(customer_id),
    appliance_type   TEXT NOT NULL,
    issue_summary    TEXT NOT NULL,
    landmark         TEXT NOT NULL,
    preferred_slot   TEXT NOT NULL,
    flexible_slots   TEXT NOT NULL DEFAULT '[]',
    priority         INTEGER NOT NULL DEFAULT 100,
    status           TEXT NOT NULL DEFAULT 'waiting',
    assigned_slot    TEXT,
    assigned_tech_id TEXT REFERENCES technicians(technician_id),
    reason           TEXT
);

CREATE TABLE IF NOT EXISTS call_responses (
    response_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id        TEXT NOT NULL UNIQUE,
    visit_id       TEXT NOT NULL REFERENCES visits(visit_id),
    customer_id    TEXT NOT NULL REFERENCES customers(customer_id),
    answered       INTEGER NOT NULL,
    raw_dtmf_input TEXT,
    call_outcome   TEXT NOT NULL,
    attempt_number INTEGER NOT NULL DEFAULT 1,
    agent_reply    TEXT NOT NULL,
    mongo_log_ref  TEXT,
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS final_schedule (
    schedule_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    service_date    TEXT NOT NULL,
    technician_id   TEXT NOT NULL REFERENCES technicians(technician_id),
    time_slot       TEXT NOT NULL,
    visit_id        TEXT REFERENCES visits(visit_id),
    waitlist_id     TEXT REFERENCES waiting_list(waitlist_id),
    customer_id     TEXT NOT NULL REFERENCES customers(customer_id),
    appliance_type  TEXT NOT NULL,
    entry_type      TEXT NOT NULL,
    decision_reason TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (service_date, technician_id, time_slot),
    CHECK ((visit_id IS NOT NULL AND waitlist_id IS NULL) OR (visit_id IS NULL AND waitlist_id IS NOT NULL))
);
"""


class SqliteRelationalStore(RelationalStore):
    """In-memory SQLite mirror preserving PostgreSQL foreign keys and UNIQUE constraints."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON;")

    def init_schema(self) -> None:
        self.conn.executescript(SQLITE_MIRROR_SCHEMA)
        self.conn.commit()

    def seed(self, seed_data: dict[str, Any], service_date: str, reset: bool = True) -> None:
        if reset:
            for tbl in ("final_schedule", "call_responses", "waiting_list", "visits", "technicians", "customers"):
                self.conn.execute(f"DELETE FROM {tbl}")
        for c in seed_data["customers"]:
            self.conn.execute(
                "INSERT INTO customers (customer_id, name, phone, language, address, do_not_call) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (c["customer_id"], c["name"], c["phone"], c["language"], c["address"], int(c["do_not_call"])),
            )
        for t in seed_data["technicians"]:
            self.conn.execute(
                "INSERT INTO technicians (technician_id, name, phone, zone, skills_json, active) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (t["technician_id"], t["name"], t["phone"], t["zone"], json.dumps(t["skills"]), int(t["active"])),
            )
        for v in seed_data["visits"]:
            self.conn.execute(
                "INSERT INTO visits (visit_id, service_date, customer_id, appliance_type, "
                "scheduled_slot, assigned_technician_id, status, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    v["visit_id"],
                    service_date,
                    v["customer_id"],
                    v["appliance_type"],
                    v["scheduled_slot"],
                    v["assigned_technician_id"],
                    v["status"],
                    v.get("notes"),
                ),
            )
        for w in seed_data["waiting_list"]:
            self.conn.execute(
                "INSERT INTO waiting_list (waitlist_id, service_date, customer_id, appliance_type, "
                "issue_summary, landmark, preferred_slot, flexible_slots, priority, status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    w["waitlist_id"],
                    service_date,
                    w["customer_id"],
                    w["appliance_type"],
                    w["issue_summary"],
                    w["landmark"],
                    w["preferred_slot"],
                    json.dumps(w["flexible_slots"]),
                    w["priority"],
                    w["status"],
                ),
            )
        self.conn.commit()

    def _row(self, row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        d = dict(row)
        if "do_not_call" in d:
            d["do_not_call"] = bool(d["do_not_call"])
        if "active" in d:
            d["active"] = bool(d["active"])
        if "answered" in d:
            d["answered"] = bool(d["answered"])
        if "skills_json" in d:
            d["skills"] = json.loads(d.pop("skills_json"))
        if "flexible_slots" in d and isinstance(d["flexible_slots"], str):
            d["flexible_slots"] = json.loads(d["flexible_slots"])
        return d

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM customers WHERE customer_id = ?", (customer_id,)).fetchone()
        return self._row(row)

    def set_customer_dnd(self, customer_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            "UPDATE customers SET do_not_call = 1, dnd_updated_at = ? WHERE customer_id = ?",
            (now, customer_id),
        )
        self.conn.commit()

    def get_visit(self, visit_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT v.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
            FROM visits v JOIN customers c ON c.customer_id = v.customer_id
            WHERE v.visit_id = ?
            """,
            (visit_id,),
        ).fetchone()
        return self._row(row)

    def list_visits(self, service_date: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT v.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
            FROM visits v JOIN customers c ON c.customer_id = v.customer_id
            WHERE v.service_date = ?
            ORDER BY v.scheduled_slot ASC, v.visit_id ASC
            """,
            (service_date,),
        ).fetchall()
        return [self._row(r) for r in rows]  # type: ignore[misc]

    def list_technicians(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM technicians WHERE active = 1 ORDER BY technician_id ASC").fetchall()
        return [self._row(r) for r in rows]  # type: ignore[misc]

    def list_waiting_list(self, service_date: str, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self.conn.execute(
                """
                SELECT w.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                FROM waiting_list w JOIN customers c ON c.customer_id = w.customer_id
                WHERE w.service_date = ? AND w.status = ?
                ORDER BY w.priority ASC
                """,
                (service_date, status),
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                SELECT w.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                FROM waiting_list w JOIN customers c ON c.customer_id = w.customer_id
                WHERE w.service_date = ?
                ORDER BY w.priority ASC
                """,
                (service_date,),
            ).fetchall()
        return [self._row(r) for r in rows]  # type: ignore[misc]

    def record_call_response(self, record: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """
            INSERT INTO call_responses (
                call_id, visit_id, customer_id, answered, raw_dtmf_input,
                call_outcome, attempt_number, agent_reply, mongo_log_ref, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(call_id) DO UPDATE SET
                call_outcome = excluded.call_outcome,
                agent_reply = excluded.agent_reply,
                mongo_log_ref = excluded.mongo_log_ref
            """,
            (
                record["call_id"],
                record["visit_id"],
                record["customer_id"],
                int(record["answered"]),
                record.get("raw_dtmf_input"),
                record["call_outcome"],
                record.get("attempt_number", 1),
                record["agent_reply"],
                record.get("mongo_log_ref"),
                now,
            ),
        )
        self.conn.commit()

    def update_visit_status(
        self,
        visit_id: str,
        status: str,
        *,
        issue_summary: str | None = None,
        address_landmark: str | None = None,
        notes: str | None = None,
        release_technician: bool = False,
        scheduled_slot: str | None = None,
        assigned_technician_id: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        if release_technician:
            self.conn.execute(
                """
                UPDATE visits
                SET status = ?,
                    assigned_technician_id = NULL,
                    issue_summary = COALESCE(?, issue_summary),
                    address_landmark = COALESCE(?, address_landmark),
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE visit_id = ?
                """,
                (status, issue_summary, address_landmark, notes, now, visit_id),
            )
        else:
            self.conn.execute(
                """
                UPDATE visits
                SET status = ?,
                    scheduled_slot = COALESCE(?, scheduled_slot),
                    assigned_technician_id = COALESCE(?, assigned_technician_id),
                    issue_summary = COALESCE(?, issue_summary),
                    address_landmark = COALESCE(?, address_landmark),
                    notes = COALESCE(?, notes),
                    updated_at = ?
                WHERE visit_id = ?
                """,
                (
                    status,
                    scheduled_slot,
                    assigned_technician_id,
                    issue_summary,
                    address_landmark,
                    notes,
                    now,
                    visit_id,
                ),
            )
        self.conn.commit()

    def release_final_schedule_for_visit(self, visit_id: str) -> None:
        self.conn.execute("DELETE FROM final_schedule WHERE visit_id = ?", (visit_id,))
        self.conn.commit()

    def find_available_technicians(
        self,
        service_date: str,
        time_slot: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, Any]]:
        placeholders = ",".join("?" for _ in ACTIVE_HOLD_STATUSES)
        techs = self.list_technicians()
        available: list[dict[str, Any]] = []
        for t in techs:
            if appliance_type not in t["skills"]:
                continue
            fs_hit = self.conn.execute(
                """
                SELECT 1 FROM final_schedule
                WHERE service_date = ? AND technician_id = ? AND time_slot = ?
                  AND (? IS NULL OR COALESCE(visit_id, '') <> ?)
                LIMIT 1
                """,
                (service_date, t["technician_id"], time_slot, exclude_visit_id, exclude_visit_id or ""),
            ).fetchone()
            if fs_hit:
                continue
            v_hit = self.conn.execute(
                f"""
                SELECT 1 FROM visits
                WHERE service_date = ? AND assigned_technician_id = ? AND scheduled_slot = ?
                  AND status IN ({placeholders})
                  AND (? IS NULL OR visit_id <> ?)
                LIMIT 1
                """,
                (
                    service_date,
                    t["technician_id"],
                    time_slot,
                    *ACTIVE_HOLD_STATUSES,
                    exclude_visit_id,
                    exclude_visit_id or "",
                ),
            ).fetchone()
            if v_hit:
                continue
            available.append(t)
        return available

    def list_open_slots(
        self,
        service_date: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, str]]:
        options: list[dict[str, str]] = []
        for slot in VALID_TIME_SLOTS:
            for tech in self.find_available_technicians(
                service_date, slot, appliance_type, exclude_visit_id=exclude_visit_id
            ):
                options.append(
                    {
                        "time_slot": slot,
                        "technician_id": tech["technician_id"],
                        "technician_name": tech["name"],
                    }
                )
        return options

    def book_final_schedule(self, entry: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        visit_id = entry.get("visit_id")
        try:
            if visit_id:
                existing = self.conn.execute(
                    "SELECT schedule_id FROM final_schedule WHERE visit_id = ?",
                    (visit_id,),
                ).fetchone()
                if existing:
                    self.conn.execute(
                        """
                        UPDATE final_schedule
                        SET service_date = ?,
                            technician_id = ?,
                            time_slot = ?,
                            appliance_type = ?,
                            entry_type = ?,
                            decision_reason = ?,
                            created_at = ?
                        WHERE visit_id = ?
                        """,
                        (
                            entry["service_date"],
                            entry["technician_id"],
                            entry["time_slot"],
                            entry["appliance_type"],
                            entry["entry_type"],
                            entry["decision_reason"],
                            now,
                            visit_id,
                        ),
                    )
                    self.conn.commit()
                    return

            self.conn.execute(
                """
                INSERT INTO final_schedule (
                    service_date, technician_id, time_slot, visit_id, waitlist_id,
                    customer_id, appliance_type, entry_type, decision_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["service_date"],
                    entry["technician_id"],
                    entry["time_slot"],
                    visit_id,
                    entry.get("waitlist_id"),
                    entry["customer_id"],
                    entry["appliance_type"],
                    entry["entry_type"],
                    entry["decision_reason"],
                    now,
                ),
            )
            self.conn.commit()
        except sqlite3.IntegrityError as exc:
            self.conn.rollback()
            raise DuplicateSlotError(
                f"Slot already booked for {entry['technician_id']} on "
                f"{entry['service_date']} at {entry['time_slot']}"
            ) from exc

    def promote_waitlist_entry(
        self,
        waitlist_id: str,
        assigned_tech_id: str,
        assigned_slot: str,
        reason: str,
    ) -> None:
        self.conn.execute(
            """
            UPDATE waiting_list
            SET status = 'promoted', assigned_tech_id = ?, assigned_slot = ?, reason = ?
            WHERE waitlist_id = ?
            """,
            (assigned_tech_id, assigned_slot, reason, waitlist_id),
        )
        self.conn.commit()

    def update_waitlist_reason(self, waitlist_id: str, reason: str) -> None:
        self.conn.execute(
            "UPDATE waiting_list SET reason = ? WHERE waitlist_id = ?",
            (reason, waitlist_id),
        )
        self.conn.commit()

    def get_final_schedule_by_technician(self, service_date: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT
                fs.service_date,
                t.technician_id,
                t.name AS technician_name,
                t.zone,
                fs.time_slot,
                fs.entry_type,
                COALESCE(fs.visit_id, fs.waitlist_id) AS booking_ref,
                c.name AS customer_name,
                c.phone AS customer_phone,
                fs.appliance_type,
                fs.decision_reason
            FROM final_schedule fs
            JOIN technicians t ON t.technician_id = fs.technician_id
            JOIN customers c ON c.customer_id = fs.customer_id
            WHERE fs.service_date = ?
            ORDER BY t.technician_id ASC, fs.time_slot ASC
            """,
            (service_date,),
        ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        self.conn.close()


class InMemoryMongoStore(DocumentStore):
    """In-memory mirror of the three MongoDB collections."""

    def __init__(self) -> None:
        self.transcripts: dict[str, dict[str, Any]] = {}
        self.extracted: dict[str, dict[str, Any]] = {}
        self.decisions: dict[str, dict[str, Any]] = {}

    def reset(self) -> None:
        self.transcripts.clear()
        self.extracted.clear()
        self.decisions.clear()

    def save_call_record(
        self,
        *,
        transcript_doc: dict[str, Any],
        extracted_doc: dict[str, Any] | None,
        decision_doc: dict[str, Any],
    ) -> str:
        now = datetime.now(timezone.utc).isoformat()
        call_id = decision_doc["call_id"]
        self.transcripts[call_id] = copy.deepcopy({**transcript_doc, "created_at": transcript_doc.get("created_at", now)})
        if extracted_doc is not None:
            self.extracted[call_id] = copy.deepcopy({**extracted_doc, "created_at": extracted_doc.get("created_at", now)})
        self.decisions[call_id] = copy.deepcopy({**decision_doc, "created_at": decision_doc.get("created_at", now)})
        return call_id

    def get_sample_document(self, call_id: str | None = None) -> dict[str, Any] | None:
        if not self.decisions:
            return None
        cid = call_id if call_id and call_id in self.decisions else next(iter(self.decisions))
        return {
            "collection": "agent_decision_logs",
            "document": copy.deepcopy(self.decisions[cid]),
            "linked_transcript": copy.deepcopy(self.transcripts.get(cid)),
            "linked_extracted_json": copy.deepcopy(self.extracted.get(cid)),
        }

    def find_human_handoffs(self) -> list[dict[str, Any]]:
        matches = [
            {
                "call_id": d["call_id"],
                "visit_id": d["visit_id"],
                "customer_id": d["customer_id"],
                "handoff_priority": d.get("handoff_priority"),
                "handoff_category": d.get("handoff_category"),
                "decision_status": d["decision_status"],
                "decision_reason": d["decision_reason"],
                "rag_answered": d.get("rag_answered"),
                "created_at": d["created_at"],
            }
            for d in self.decisions.values()
            if d.get("human_handoff") is True
        ]
        matches.sort(key=lambda r: (r["handoff_priority"] or "P9", r["created_at"]))
        return matches

    def list_decision_logs(self) -> list[dict[str, Any]]:
        return sorted((copy.deepcopy(d) for d in self.decisions.values()), key=lambda r: r["visit_id"])

    def close(self) -> None:
        return None
