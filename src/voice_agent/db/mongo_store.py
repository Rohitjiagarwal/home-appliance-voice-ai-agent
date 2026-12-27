"""Real MongoDB document store using pymongo for transcripts, extracted JSON, and decision logs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient

from voice_agent.db.base import DocumentStore


class MongoDocumentStore(DocumentStore):
    """Stores unstructured/evolving conversation artifacts in three MongoDB collections."""

    def __init__(self, uri: str, db_name: str) -> None:
        self.client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        self.db = self.client[db_name]
        self.transcripts = self.db["call_transcripts"]
        self.extracted = self.db["extracted_json"]
        self.decisions = self.db["agent_decision_logs"]
        self._ensure_indexes()

    def _ensure_indexes(self) -> None:
        self.transcripts.create_index([("call_id", ASCENDING)], unique=True)
        self.transcripts.create_index([("visit_id", ASCENDING), ("created_at", DESCENDING)])
        self.extracted.create_index([("call_id", ASCENDING)], unique=True)
        self.decisions.create_index([("call_id", ASCENDING)], unique=True)
        self.decisions.create_index(
            [("human_handoff", ASCENDING), ("handoff_priority", ASCENDING), ("created_at", DESCENDING)]
        )

    def reset(self) -> None:
        self.transcripts.delete_many({})
        self.extracted.delete_many({})
        self.decisions.delete_many({})

    def save_call_record(
        self,
        *,
        transcript_doc: dict[str, Any],
        extracted_doc: dict[str, Any] | None,
        decision_doc: dict[str, Any],
    ) -> str:
        now = datetime.now(timezone.utc).isoformat()
        call_id = decision_doc["call_id"]
        t_doc = {**transcript_doc, "created_at": transcript_doc.get("created_at", now)}
        self.transcripts.replace_one({"call_id": call_id}, t_doc, upsert=True)

        if extracted_doc is not None:
            e_doc = {**extracted_doc, "created_at": extracted_doc.get("created_at", now)}
            self.extracted.replace_one({"call_id": call_id}, e_doc, upsert=True)

        d_doc = {**decision_doc, "created_at": decision_doc.get("created_at", now)}
        self.decisions.replace_one({"call_id": call_id}, d_doc, upsert=True)
        return call_id

    def get_sample_document(self, call_id: str | None = None) -> dict[str, Any] | None:
        query = {"call_id": call_id} if call_id else {}
        doc = self.decisions.find_one(query, {"_id": 0})
        if not doc:
            return None
        cid = doc["call_id"]
        transcript = self.transcripts.find_one({"call_id": cid}, {"_id": 0})
        extracted = self.extracted.find_one({"call_id": cid}, {"_id": 0})
        return {
            "collection": "agent_decision_logs",
            "document": doc,
            "linked_transcript": transcript,
            "linked_extracted_json": extracted,
        }

    def find_human_handoffs(self) -> list[dict[str, Any]]:
        cursor = self.decisions.find(
            {"human_handoff": True},
            {
                "_id": 0,
                "call_id": 1,
                "visit_id": 1,
                "customer_id": 1,
                "handoff_priority": 1,
                "handoff_category": 1,
                "decision_status": 1,
                "decision_reason": 1,
                "rag_answered": 1,
                "created_at": 1,
            },
        ).sort([("handoff_priority", ASCENDING), ("created_at", DESCENDING)])
        return list(cursor)

    def list_decision_logs(self) -> list[dict[str, Any]]:
        return list(self.decisions.find({}, {"_id": 0}).sort([("visit_id", ASCENDING)]))

    def close(self) -> None:
        self.client.close()
