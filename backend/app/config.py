from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(REPO_DIR / ".env", BACKEND_DIR / ".env"), extra="ignore")

    database_url: str = "postgresql+psycopg://tax:tax@localhost:5432/tax_advisor"

    llm_model: str = "gemini/gemini-3.5-flash"
    llm_temperature: float = 0.1
    llm_max_tokens: int = 2048

    embedding_model: str = "gemini/gemini-embedding-2"
    embedding_dim: int = 768
    embedding_batch_size: int = 50

    rerank_model: str = ""
    rerank_candidates: int = 30  # fused candidates passed to the reranker

    # Small fast model for the input guard (scope / evasion / injection); empty = heuristics only
    guard_model: str = ""
    # Reasoning models (e.g. gpt-oss) can spend the whole token budget on hidden reasoning and return no
    # content; short classification calls use low effort. Ignored by models without reasoning controls.
    guard_reasoning_effort: str = "low"

    # LLM-as-judge for evals; ideally a different model family than the generator (self-preference bias)
    judge_model: str = ""

    # Retrieval
    retrieval_candidates: int = 30  # per retriever (vector / lexical)
    retrieval_top_k: int = 8  # chunks passed to the LLM
    rrf_k: int = 60
    retrievers: str = "vector,lexical,exact_ref,concept_ref"  # comma-separated; for ablations

    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    data_dir: Path = BACKEND_DIR / "data"

    @property
    def retriever_set(self) -> set[str]:
        return {r.strip() for r in self.retrievers.split(",") if r.strip()}

    @property
    def tracing_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
