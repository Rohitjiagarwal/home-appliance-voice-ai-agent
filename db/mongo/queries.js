// =========================================================================
// Home Appliance Repair Voice AI Agent — MongoDB Queries & Indexes
// Collections:
//   - call_transcripts    : raw multilingual conversation turns
//   - extracted_json      : evolving LLM structured outputs (Hindi/English)
//   - agent_decision_logs : per-run routing trace, human handoff metadata, reasons
// =========================================================================

// 1. Recommended indexes (executed automatically by mongo_store.py)
db.call_transcripts.createIndex({ call_id: 1 }, { unique: true });
db.call_transcripts.createIndex({ visit_id: 1, created_at: -1 });
db.extracted_json.createIndex({ call_id: 1 }, { unique: true });
db.agent_decision_logs.createIndex({ call_id: 1 }, { unique: true });
db.agent_decision_logs.createIndex({ human_handoff: 1, handoff_priority: 1, created_at: -1 });

// 2. REQUIRED DEMO QUERY: Find all cases sent to a human (newest urgent first)
db.agent_decision_logs.find(
  { human_handoff: true },
  {
    _id: 0,
    call_id: 1,
    visit_id: 1,
    customer_id: 1,
    handoff_priority: 1,
    handoff_category: 1,
    decision_status: 1,
    decision_reason: 1,
    rag_answered: 1,
    created_at: 1
  }
).sort({ handoff_priority: 1, created_at: -1 });

// 3. Bonus: Fetch one full case joining decision log + transcript + extracted JSON
db.agent_decision_logs.aggregate([
  { $match: { human_handoff: true } },
  {
    $lookup: {
      from: "call_transcripts",
      localField: "call_id",
      foreignField: "call_id",
      as: "transcript"
    }
  },
  {
    $lookup: {
      from: "extracted_json",
      localField: "call_id",
      foreignField: "call_id",
      as: "extracted"
    }
  },
  { $limit: 5 }
]);

// 4. Bonus: Count human handoffs by category (safety, ambiguity, full_slot, unknown_price, dnd)
db.agent_decision_logs.aggregate([
  { $match: { human_handoff: true } },
  { $group: { _id: "$handoff_category", count: { $sum: 1 } } },
  { $sort: { count: -1 } }
]);
