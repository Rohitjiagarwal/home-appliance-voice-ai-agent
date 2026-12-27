"""Real PostgreSQL relational store using psycopg3 with strict anti-double-booking constraints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import psycopg
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row

from voice_agent.config import PROJECT_ROOT
from voice_agent.db.base import DuplicateSlotError, RelationalStore
from voice_agent.schemas import VALID_TIME_SLOTS

ACTIVE_HOLD_STATUSES = (
    "scheduled",
    "confirmed",
    "wrong_key_retry",
    "no_answer_retry",
    "escalated_urgent",
    "human_handoff",
)


class PostgresRelationalStore(RelationalStore):
    """Production relational repository backed by PostgreSQL."""

    def __init__(self, dsn: str, schema_path: Path | None = None) -> None:
        self.dsn = dsn
        self.schema_path = schema_path or (PROJECT_ROOT / "db" / "postgres" / "schema.sql")
        self.conn = psycopg.connect(dsn, row_factory=dict_row, autocommit=False)

    def init_schema(self) -> None:
        sql = self.schema_path.read_text(encoding="utf-8")
        with self.conn.cursor() as cur:
            cur.execute(sql)
        self.conn.commit()

    def seed(self, seed_data: dict[str, Any], service_date: str, reset: bool = True) -> None:
        with self.conn.cursor() as cur:
            if reset:
                cur.execute(
                    "TRUNCATE final_schedule, call_responses, waiting_list, visits, technicians, customers "
                    "RESTART IDENTITY CASCADE"
                )
            for c in seed_data["customers"]:
                cur.execute(
                    """
                    INSERT INTO customers (customer_id, name, phone, language, address, do_not_call)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (customer_id) DO UPDATE SET
                        name = EXCLUDED.name,
                        phone = EXCLUDED.phone,
                        language = EXCLUDED.language,
                        address = EXCLUDED.address,
                        do_not_call = EXCLUDED.do_not_call
                    """,
                    (c["customer_id"], c["name"], c["phone"], c["language"], c["address"], c["do_not_call"]),
                )
            for t in seed_data["technicians"]:
                cur.execute(
                    """
                    INSERT INTO technicians (technician_id, name, phone, zone, skills, active)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (technician_id) DO UPDATE SET
                        name = EXCLUDED.name,
                        zone = EXCLUDED.zone,
                        skills = EXCLUDED.skills,
                        active = EXCLUDED.active
                    """,
                    (t["technician_id"], t["name"], t["phone"], t["zone"], t["skills"], t["active"]),
                )
            for v in seed_data["visits"]:
                cur.execute(
                    """
                    INSERT INTO visits (
                        visit_id, service_date, customer_id, appliance_type,
                        scheduled_slot, assigned_technician_id, status, notes
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (visit_id) DO NOTHING
                    """,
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
                cur.execute(
                    """
                    INSERT INTO waiting_list (
                        waitlist_id, service_date, customer_id, appliance_type,
                        issue_summary, landmark, preferred_slot, flexible_slots, priority, status
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (waitlist_id) DO NOTHING
                    """,
                    (
                        w["waitlist_id"],
                        service_date,
                        w["customer_id"],
                        w["appliance_type"],
                        w["issue_summary"],
                        w["landmark"],
                        w["preferred_slot"],
                        w["flexible_slots"],
                        w["priority"],
                        w["status"],
                    ),
                )
        self.conn.commit()

    def get_customer(self, customer_id: str) -> dict[str, Any] | None:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM customers WHERE customer_id = %s", (customer_id,))
            return cur.fetchone()

    def set_customer_dnd(self, customer_id: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE customers SET do_not_call = TRUE, dnd_updated_at = NOW() WHERE customer_id = %s",
                (customer_id,),
            )
        self.conn.commit()

    def get_visit(self, visit_id: str) -> dict[str, Any] | None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT v.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                FROM visits v
                JOIN customers c ON c.customer_id = v.customer_id
                WHERE v.visit_id = %s
                """,
                (visit_id,),
            )
            row = cur.fetchone()
            if row and hasattr(row["service_date"], "isoformat"):
                row["service_date"] = row["service_date"].isoformat()
            return row

    def list_visits(self, service_date: str) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT v.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                FROM visits v
                JOIN customers c ON c.customer_id = v.customer_id
                WHERE v.service_date = %s
                ORDER BY v.scheduled_slot ASC, v.visit_id ASC
                """,
                (service_date,),
            )
            rows = cur.fetchall()
            for r in rows:
                if hasattr(r["service_date"], "isoformat"):
                    r["service_date"] = r["service_date"].isoformat()
            return rows

    def list_technicians(self) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute("SELECT * FROM technicians WHERE active = TRUE ORDER BY technician_id ASC")
            return cur.fetchall()

    def list_waiting_list(self, service_date: str, status: str | None = None) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            if status:
                cur.execute(
                    """
                    SELECT w.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.service_date = %s AND w.status = %s
                    ORDER BY w.priority ASC
                    """,
                    (service_date, status),
                )
            else:
                cur.execute(
                    """
                    SELECT w.*, c.name AS customer_name, c.phone AS customer_phone, c.do_not_call
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.service_date = %s
                    ORDER BY w.priority ASC
                    """,
                    (service_date,),
                )
            rows = cur.fetchall()
            for r in rows:
                if hasattr(r["service_date"], "isoformat"):
                    r["service_date"] = r["service_date"].isoformat()
            return rows

    def record_call_response(self, record: dict[str, Any]) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO call_responses (
                    call_id, visit_id, customer_id, answered, raw_dtmf_input,
                    call_outcome, attempt_number, agent_reply, mongo_log_ref
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (call_id) DO UPDATE SET
                    call_outcome = EXCLUDED.call_outcome,
                    agent_reply = EXCLUDED.agent_reply,
                    mongo_log_ref = EXCLUDED.mongo_log_ref
                """,
                (
                    record["call_id"],
                    record["visit_id"],
                    record["customer_id"],
                    record["answered"],
                    record.get("raw_dtmf_input"),
                    record["call_outcome"],
                    record.get("attempt_number", 1),
                    record["agent_reply"],
                    record.get("mongo_log_ref"),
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
        with self.conn.cursor() as cur:
            if release_technician:
                cur.execute(
                    """
                    UPDATE visits
                    SET status = %s,
                        assigned_technician_id = NULL,
                        issue_summary = COALESCE(%s, issue_summary),
                        address_landmark = COALESCE(%s, address_landmark),
                        notes = COALESCE(%s, notes),
                        updated_at = NOW()
                    WHERE visit_id = %s
                    """,
                    (status, issue_summary, address_landmark, notes, visit_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE visits
                    SET status = %s,
                        scheduled_slot = COALESCE(%s, scheduled_slot),
                        assigned_technician_id = COALESCE(%s, assigned_technician_id),
                        issue_summary = COALESCE(%s, issue_summary),
                        address_landmark = COALESCE(%s, address_landmark),
                        notes = COALESCE(%s, notes),
                        updated_at = NOW()
                    WHERE visit_id = %s
                    """,
                    (
                        status,
                        scheduled_slot,
                        assigned_technician_id,
                        issue_summary,
                        address_landmark,
                        notes,
                        visit_id,
                    ),
                )
        self.conn.commit()

    def release_final_schedule_for_visit(self, visit_id: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute("DELETE FROM final_schedule WHERE visit_id = %s", (visit_id,))
        self.conn.commit()

    def find_available_technicians(
        self,
        service_date: str,
        time_slot: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(
                """
                SELECT t.*
                FROM technicians t
                WHERE t.active = TRUE
                  AND %s::text = ANY(t.skills)
                  AND NOT EXISTS (
                      SELECT 1 FROM final_schedule fs
                      WHERE fs.service_date = %s::date
                        AND fs.technician_id = t.technician_id
                        AND fs.time_slot = %s::text
                        AND (%s::text IS NULL OR fs.visit_id IS DISTINCT FROM %s::text)
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM visits v
                      WHERE v.service_date = %s::date
                        AND v.assigned_technician_id = t.technician_id
                        AND v.scheduled_slot = %s::text
                        AND v.status = ANY(%s::text[])
                        AND (%s::text IS NULL OR v.visit_id <> %s::text)
                  )
                ORDER BY t.technician_id ASC
                """,
                (
                    appliance_type,
                    service_date,
                    time_slot,
                    exclude_visit_id,
                    exclude_visit_id,
                    service_date,
                    time_slot,
                    list(ACTIVE_HOLD_STATUSES),
                    exclude_visit_id,
                    exclude_visit_id,
                ),
            )
            return cur.fetchall()

    def list_open_slots(
        self,
        service_date: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, str]]:
        options: list[dict[str, str]] = []
        for slot in VALID_TIME_SLOTS:
            techs = self.find_available_technicians(
                service_date, slot, appliance_type, exclude_visit_id=exclude_visit_id
            )
            for tech in techs:
                options.append(
                    {
                        "time_slot": slot,
                        "technician_id": tech["technician_id"],
                        "technician_name": tech["name"],
                    }
                )
        return options

    def book_final_schedule(self, entry: dict[str, Any]) -> None:
        visit_id = entry.get("visit_id")
        try:
            with self.conn.cursor() as cur:
                # Lock technician row so concurrent workers serialize slot checks cleanly.
                cur.execute(
                    "SELECT technician_id FROM technicians WHERE technician_id = %s FOR UPDATE",
                    (entry["technician_id"],),
                )
                if visit_id:
                    cur.execute(
                        "SELECT schedule_id FROM final_schedule WHERE visit_id = %s",
                        (visit_id,),
                    )
                    if cur.fetchone():
                        cur.execute(
                            """
                            UPDATE final_schedule
                            SET service_date = %s,
                                technician_id = %s,
                                time_slot = %s,
                                appliance_type = %s,
                                entry_type = %s,
                                decision_reason = %s,
                                created_at = NOW()
                            WHERE visit_id = %s
                            """,
                            (
                                entry["service_date"],
                                entry["technician_id"],
                                entry["time_slot"],
                                entry["appliance_type"],
                                entry["entry_type"],
                                entry["decision_reason"],
                                visit_id,
                            ),
                        )
                        self.conn.commit()
                        return

                cur.execute(
                    """
                    INSERT INTO final_schedule (
                        service_date, technician_id, time_slot, visit_id, waitlist_id,
                        customer_id, appliance_type, entry_type, decision_reason
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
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
                    ),
                )
            self.conn.commit()
        except UniqueViolation as exc:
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
        with self.conn.cursor() as cur:
            cur.execute(
                """
                UPDATE waiting_list
                SET status = 'promoted',
                    assigned_tech_id = %s,
                    assigned_slot = %s,
                    reason = %s,
                    updated_at = NOW()
                WHERE waitlist_id = %s
                """,
                (assigned_tech_id, assigned_slot, reason, waitlist_id),
            )
        self.conn.commit()

    def update_waitlist_reason(self, waitlist_id: str, reason: str) -> None:
        with self.conn.cursor() as cur:
            cur.execute(
                "UPDATE waiting_list SET reason = %s, updated_at = NOW() WHERE waitlist_id = %s",
                (reason, waitlist_id),
            )
        self.conn.commit()

    def get_final_schedule_by_technician(self, service_date: str) -> list[dict[str, Any]]:
        with self.conn.cursor() as cur:
            cur.execute(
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
                WHERE fs.service_date = %s
                ORDER BY t.technician_id ASC, fs.time_slot ASC
                """,
                (service_date,),
            )
            rows = cur.fetchall()
            for r in rows:
                if hasattr(r["service_date"], "isoformat"):
                    r["service_date"] = r["service_date"].isoformat()
            return rows

    def close(self) -> None:
        self.conn.close()
