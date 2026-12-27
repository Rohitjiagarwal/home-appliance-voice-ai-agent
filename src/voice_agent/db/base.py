"""Abstract interfaces for relational (PostgreSQL) and document (MongoDB) stores."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class DuplicateSlotError(RuntimeError):
    """Raised when attempting to double-book a (service_date, technician_id, time_slot)."""


class RelationalStore(ABC):
    """Transactional relational store backing customers, technicians, visits, waitlist, calls, schedule."""

    @abstractmethod
    def init_schema(self) -> None: ...

    @abstractmethod
    def seed(self, seed_data: dict[str, Any], service_date: str, reset: bool = True) -> None: ...

    @abstractmethod
    def get_customer(self, customer_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def set_customer_dnd(self, customer_id: str) -> None: ...

    @abstractmethod
    def get_visit(self, visit_id: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def list_visits(self, service_date: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_technicians(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_waiting_list(self, service_date: str, status: str | None = None) -> list[dict[str, Any]]: ...

    @abstractmethod
    def record_call_response(self, record: dict[str, Any]) -> None: ...

    @abstractmethod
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
    ) -> None: ...

    @abstractmethod
    def release_final_schedule_for_visit(self, visit_id: str) -> None: ...

    @abstractmethod
    def find_available_technicians(
        self,
        service_date: str,
        time_slot: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_open_slots(
        self,
        service_date: str,
        appliance_type: str,
        exclude_visit_id: str | None = None,
    ) -> list[dict[str, str]]: ...

    @abstractmethod
    def book_final_schedule(self, entry: dict[str, Any]) -> None:
        """Atomically book (service_date, technician_id, time_slot). Raises DuplicateSlotError on clash."""

    @abstractmethod
    def promote_waitlist_entry(
        self,
        waitlist_id: str,
        assigned_tech_id: str,
        assigned_slot: str,
        reason: str,
    ) -> None: ...

    @abstractmethod
    def update_waitlist_reason(self, waitlist_id: str, reason: str) -> None: ...

    @abstractmethod
    def get_final_schedule_by_technician(self, service_date: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def close(self) -> None: ...


class DocumentStore(ABC):
    """Document store backing call transcripts, extracted JSON, and agent decision logs."""

    @abstractmethod
    def reset(self) -> None: ...

    @abstractmethod
    def save_call_record(
        self,
        *,
        transcript_doc: dict[str, Any],
        extracted_doc: dict[str, Any] | None,
        decision_doc: dict[str, Any],
    ) -> str: ...

    @abstractmethod
    def get_sample_document(self, call_id: str | None = None) -> dict[str, Any] | None: ...

    @abstractmethod
    def find_human_handoffs(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def list_decision_logs(self) -> list[dict[str, Any]]: ...

    @abstractmethod
    def close(self) -> None: ...
