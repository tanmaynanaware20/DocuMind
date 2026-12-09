import os
import time
from typing import Optional, Any, List
from dotenv import load_dotenv

load_dotenv()


def _is_placeholder(val: Optional[str]) -> bool:
    if not val:
        return True
    lowered = val.strip().lower()
    return (
        not lowered
        or lowered.startswith("your_")
        or "here" in lowered
        or lowered in {"changeme", "none", "null"}
    )


class LLMProvider:
    """
    Centralized LangChain LLM and Embeddings factory supporting OpenAI,
    Google Gemini, and Groq, with fast circuit-breaker fallback when a
    provider has no remaining credits or is unreachable.
    """

    _cooldown_until: float = 0.0
    _cooldown_reason: Optional[str] = None

    @classmethod
    def mark_temporarily_unavailable(cls, exc: Exception, cooldown_seconds: int = 120) -> None:
        msg = str(exc).lower()
        if any(k in msg for k in ("429", "no credits", "insufficient_quota", "401", "invalid_api_key", "authentication")):
            cls._cooldown_until = time.time() + cooldown_seconds
            cls._cooldown_reason = str(exc)[:180]

    @classmethod
    def is_in_cooldown(cls) -> bool:
        return time.time() < cls._cooldown_until

    @staticmethod
    def active_provider() -> Optional[str]:
        preferred = os.getenv("LLM_PROVIDER", "").strip().lower()
        openai_key = os.getenv("OPENAI_API_KEY")
        gemini_key = os.getenv("GEMINI_API_KEY")
        groq_key = os.getenv("GROQ_API_KEY")

        if preferred == "openai" and not _is_placeholder(openai_key):
            return "openai"
        if preferred == "gemini" and not _is_placeholder(gemini_key):
            return "gemini"
        if preferred == "groq" and not _is_placeholder(groq_key):
            return "groq"

        if not _is_placeholder(openai_key):
            return "openai"
        if not _is_placeholder(gemini_key):
            return "gemini"
        if not _is_placeholder(groq_key):
            return "groq"
        return None

    @classmethod
    def get_chat_model(cls, temperature: float = 0.1, model_override: Optional[str] = None) -> Optional[Any]:
        if cls.is_in_cooldown():
            return None
        provider = cls.active_provider()
        if provider == "openai":
            try:
                from langchain_openai import ChatOpenAI
                model_name = model_override or os.getenv("OPENAI_MODEL", "gpt-4o-mini")
                return ChatOpenAI(
                    model=model_name,
                    temperature=temperature,
                    api_key=os.getenv("OPENAI_API_KEY"),
                    timeout=12,
                    max_retries=0,
                )
            except Exception:
                return None

        if provider == "gemini":
            try:
                from langchain_google_genai import ChatGoogleGenerativeAI
                model_name = model_override or os.getenv("AI_MODEL", "gemini-3.5-flash-lite")
                kwargs = {
                    "model": model_name,
                    "google_api_key": os.getenv("GEMINI_API_KEY"),
                    "timeout": 15,
                    "max_retries": 1,
                }
                if "3.5" not in model_name and "2.5" not in model_name:
                    kwargs["temperature"] = temperature
                return ChatGoogleGenerativeAI(**kwargs)
            except Exception:
                return None

        if provider == "groq":
            try:
                from langchain_groq import ChatGroq
                model_name = model_override or os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile")
                return ChatGroq(
                    model=model_name,
                    temperature=temperature,
                    api_key=os.getenv("GROQ_API_KEY"),
                )
            except Exception:
                return None

        return None

    @classmethod
    def get_embeddings_model(cls) -> Optional[Any]:
        if cls.is_in_cooldown():
            return None
        provider = cls.active_provider()
        if provider == "openai":
            try:
                from langchain_openai import OpenAIEmbeddings
                emb_model = os.getenv("OPENAI_EMBEDDING_MODEL", "text-embedding-3-small")
                return OpenAIEmbeddings(
                    model=emb_model,
                    api_key=os.getenv("OPENAI_API_KEY"),
                    timeout=8,
                    max_retries=0,
                )
            except Exception:
                return None

        if provider == "gemini":
            try:
                from langchain_google_genai import GoogleGenerativeAIEmbeddings
                emb_model = os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-001")
                return GoogleGenerativeAIEmbeddings(
                    model=emb_model,
                    google_api_key=os.getenv("GEMINI_API_KEY"),
                )
            except Exception:
                return None

        return None

    @classmethod
    def embed_texts(cls, texts: List[str]) -> Optional[List[List[float]]]:
        """Compute real dense embeddings in batch using the active LangChain embedding model."""
        if not texts or cls.is_in_cooldown():
            return None
        model = cls.get_embeddings_model()
        if model is None:
            return None
        try:
            return model.embed_documents(texts)
        except Exception as exc:
            cls.mark_temporarily_unavailable(exc)
            return None

    @staticmethod
    def extract_text(response: Any) -> str:
        """Extracts plain text from LangChain AIMessage across string and multimodal block responses."""
        content = getattr(response, "content", response)
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]))
                elif isinstance(item, str):
                    parts.append(item)
            if parts:
                return "\n".join(parts)
        return str(content)

    @classmethod
    def embed_query(cls, text: str) -> Optional[List[float]]:
        if cls.is_in_cooldown():
            return None
        model = cls.get_embeddings_model()
        if model is None:
            return None
        try:
            return model.embed_query(text)
        except Exception as exc:
            cls.mark_temporarily_unavailable(exc)
            return None
