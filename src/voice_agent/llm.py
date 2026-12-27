"""LangChain LLM factory supporting mock, Ollama, OpenAI, and Gemini providers."""

from __future__ import annotations

import json
import re
from typing import Any, TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel

from voice_agent.config import Settings

T = TypeVar("T", bound=BaseModel)


def build_chat_model(settings: Settings) -> BaseChatModel | None:
    """Return a LangChain chat model for live LLM providers, or None for mock mode."""
    provider = settings.llm_provider
    if provider == "mock":
        return None
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            temperature=0,
        )
    if provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("LLM_PROVIDER=openai requires OPENAI_API_KEY in .env")
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            temperature=0,
        )
    if provider == "gemini":
        if not settings.google_api_key:
            raise ValueError("LLM_PROVIDER=gemini requires GOOGLE_API_KEY in .env")
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.google_api_key,
            temperature=0,
        )
    raise ValueError(f"Unsupported LLM_PROVIDER: {provider!r}")


def _extract_json_object(text: str) -> dict[str, Any]:
    """Robustly pull a JSON object out of a raw LLM string response."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    candidate = fenced.group(1) if fenced else text
    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"Model did not return a JSON object: {text[:240]}")
    return json.loads(candidate[start : end + 1])


def invoke_structured(
    llm: BaseChatModel,
    prompt: ChatPromptTemplate,
    variables: dict[str, Any],
    schema: type[T],
) -> T:
    """Invoke a LangChain prompt and parse strict Pydantic structured output.

    Tries native `.with_structured_output(schema)` first (supported by OpenAI, Gemini,
    and tool-capable Ollama models). Falls back to JSON-mode extraction if a smaller
    local model fails schema tool-calling.
    """
    try:
        chain = prompt | llm.with_structured_output(schema)
        result = chain.invoke(variables)
        if isinstance(result, schema):
            return result
        return schema.model_validate(result)
    except Exception:
        json_instruction = (
            "\n\nReturn ONLY a valid JSON object matching these fields:\n"
            + json.dumps(schema.model_json_schema().get("properties", {}), indent=2)
        )
        raw_chain = prompt | llm
        enriched = dict(variables)
        if "format_hint" in prompt.input_variables:
            enriched["format_hint"] = json_instruction
        message = raw_chain.invoke(enriched)
        content = message.content if hasattr(message, "content") else str(message)
        if isinstance(content, list):
            content = " ".join(str(part) for part in content)
        payload = _extract_json_object(str(content))
        return schema.model_validate(payload)
