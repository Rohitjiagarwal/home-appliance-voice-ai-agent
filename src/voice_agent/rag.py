"""Grounded RAG over the service FAQ and price list with strict human-handoff abstention."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

import numpy as np
from langchain_core.documents import Document
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.retrievers import BaseRetriever
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import ConfigDict
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from voice_agent.config import Settings
from voice_agent.llm import build_chat_model
from voice_agent.schemas import RAGResult

UNKNOWN_PRICE_PATTERNS = (
    r"how much.*repair",
    r"repair.*cost",
    r"total.*cost",
    r"kitna.*kharcha",
    r"kitna.*cost",
    r"kitne.*paise",
    r"exact.*price",
    r"estimate.*repair",
    r"pcb.*cost",
    r"compressor.*cost",
    r"motor.*cost",
    r"drum.*cost",
    r"magnetron.*cost",
)

MINOR_FIXED_ITEMS = (
    ("filter", "wet cleaning", "coil", "599"),
    ("gas top", "refrigerant", "1,800"),
    ("purifier", "sediment", "carbon", "1,200"),
    ("fuse", "399"),
    ("gasket", "door", "499"),
    ("inlet hose", "pipe", "350"),
    ("visit charge", "inspection fee", "visit fee", "diagnostic", "299"),
)

ABSTAIN_MESSAGE = (
    "I do not have the exact answer to that in our FAQ or price list. "
    "I am passing your question to a human specialist who will follow up with you."
)

UNKNOWN_REPAIR_COST_MESSAGE = (
    "I do not know the exact repair cost until a technician inspects the appliance — "
    "my price list only covers the INR 299 inspection/visit fee and a few minor fixed services. "
    "I am passing your question to a human specialist to assist with an estimate."
)

RAG_SYNTHESIS_PROMPT = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            "You are a careful home appliance repair support assistant. "
            "Answer the customer's question using ONLY the provided context chunks. "
            "If the exact answer is NOT explicitly in the context (for example, exact repair "
            "costs for internal faults/motors/PCB/compressors), respond with exactly: UNKNOWN\n"
            "Keep your answer to 1-2 concise sentences.",
        ),
        (
            "human",
            "Context:\n{context}\n\nCustomer question: {question}",
        ),
    ]
)


def load_kb_documents(kb_dir: Path) -> list[Document]:
    """Load markdown files from data/knowledge_base and split by section/chunks."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=450,
        chunk_overlap=60,
        separators=["\n## ", "\n\n", "\n", " "],
    )
    raw_docs: list[Document] = []
    for path in sorted(kb_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        sections = re.split(r"(?=\n## )", text.strip())
        for idx, section in enumerate(sections):
            clean = section.strip()
            if not clean:
                continue
            lines = [ln.strip() for ln in clean.splitlines() if ln.strip()]
            body_lines = [ln for ln in lines if not ln.startswith("#")]
            # Skip H1 title-only chunks that carry no factual answer text.
            if not body_lines:
                continue
            first_line = lines[0].lstrip("#").strip()
            raw_docs.append(
                Document(
                    page_content=clean,
                    metadata={"source": path.name, "section": first_line, "chunk_id": idx},
                )
            )
    return splitter.split_documents(raw_docs)


class TfidfCosineRetriever(BaseRetriever):
    """Zero-download LangChain BaseRetriever backed by scikit-learn TF-IDF cosine similarity."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    documents: List[Document]
    vectorizer: TfidfVectorizer
    matrix: object
    top_k: int = 3

    @classmethod
    def from_documents(cls, documents: list[Document], top_k: int = 3) -> "TfidfCosineRetriever":
        corpus = [d.page_content for d in documents]
        vectorizer = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        matrix = vectorizer.fit_transform(corpus)
        return cls(documents=documents, vectorizer=vectorizer, matrix=matrix, top_k=top_k)

    def retrieve_with_scores(self, query: str) -> list[tuple[Document, float]]:
        q_vec = self.vectorizer.transform([query])
        scores = cosine_similarity(q_vec, self.matrix).flatten()
        order = np.argsort(scores)[::-1][: self.top_k]
        return [(self.documents[int(i)], float(scores[int(i)])) for i in order]

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        return [doc for doc, _ in self.retrieve_with_scores(query)]


class KnowledgeBaseRAG:
    """RAG wrapper enforcing strict grounding: answers only from KB, else hands off to human."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.documents = load_kb_documents(settings.knowledge_base_dir)
        self.retriever = TfidfCosineRetriever.from_documents(self.documents, top_k=3)
        self.llm = build_chat_model(settings)

    @staticmethod
    def _is_unknown_repair_cost_query(question: str) -> bool:
        q = question.lower()
        asks_minor_fixed = any(
            all(tok in q for tok in group[:1]) and any(tok in q for tok in ("cleaning", "gas top", "fuse", "gasket", "inlet hose", "visit fee", "visit charge", "inspection fee", "inspection charge"))
            for group in MINOR_FIXED_ITEMS
        )
        if asks_minor_fixed:
            return False
        return any(re.search(pat, q) for pat in UNKNOWN_PRICE_PATTERNS)

    def answer(self, question: str) -> RAGResult:
        """Query FAQ/price list and refuse to hallucinate missing answers."""
        clean_q = question.strip()
        hits = self.retriever.retrieve_with_scores(clean_q)
        top_score = hits[0][1] if hits else 0.0
        sources = sorted({f"{doc.metadata['source']}::{doc.metadata['section']}" for doc, sc in hits if sc > 0})

        # Guardrail 1: Explicitly refuse unquoted major/unspecified repair cost questions.
        if self._is_unknown_repair_cost_query(clean_q):
            return RAGResult(
                question=clean_q,
                answered=False,
                answer=UNKNOWN_REPAIR_COST_MESSAGE,
                sources=sources or ["price_list.md::What Is Not Included in This Price List"],
                top_score=round(top_score, 4),
                escalate_to_human=True,
            )

        # Guardrail 2: Abstain when retrieval similarity is below threshold.
        if not hits or top_score < self.settings.rag_min_score:
            return RAGResult(
                question=clean_q,
                answered=False,
                answer=ABSTAIN_MESSAGE,
                sources=sources,
                top_score=round(top_score, 4),
                escalate_to_human=True,
            )

        # Keep only chunks with positive similarity and guard against "Not Included" chunk being returned as an answer.
        relevant_docs = [doc for doc, sc in hits if sc >= self.settings.rag_min_score]
        if all("Not Included" in doc.metadata.get("section", "") for doc in relevant_docs):
            return RAGResult(
                question=clean_q,
                answered=False,
                answer=UNKNOWN_REPAIR_COST_MESSAGE,
                sources=sources,
                top_score=round(top_score, 4),
                escalate_to_human=True,
            )

        context = "\n\n---\n\n".join(doc.page_content for doc in relevant_docs)
        if self.llm is not None:
            try:
                chain = RAG_SYNTHESIS_PROMPT | self.llm
                msg = chain.invoke({"context": context, "question": clean_q})
                text = (msg.content if hasattr(msg, "content") else str(msg)).strip()
                if not text or text.upper().startswith("UNKNOWN") or "not listed" in text.lower():
                    return RAGResult(
                        question=clean_q,
                        answered=False,
                        answer=ABSTAIN_MESSAGE,
                        sources=sources,
                        top_score=round(top_score, 4),
                        escalate_to_human=True,
                    )
                return RAGResult(
                    question=clean_q,
                    answered=True,
                    answer=text,
                    sources=sorted({f"{d.metadata['source']}::{d.metadata['section']}" for d in relevant_docs}),
                    top_score=round(top_score, 4),
                    escalate_to_human=False,
                )
            except Exception:
                pass  # Fall back to deterministic grounded extract below

        best_doc = relevant_docs[0]
        body_lines = [ln.strip() for ln in best_doc.page_content.splitlines() if ln.strip() and not ln.startswith("#")]
        concise_answer = " ".join(body_lines)
        if not concise_answer:
            return RAGResult(
                question=clean_q,
                answered=False,
                answer=ABSTAIN_MESSAGE,
                sources=sources,
                top_score=round(top_score, 4),
                escalate_to_human=True,
            )
        if len(concise_answer) > 320:
            concise_answer = concise_answer[:317].rsplit(" ", 1)[0] + "..."
        return RAGResult(
            question=clean_q,
            answered=True,
            answer=concise_answer,
            sources=[f"{best_doc.metadata['source']}::{best_doc.metadata['section']}"],
            top_score=round(top_score, 4),
            escalate_to_human=False,
        )
