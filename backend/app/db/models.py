from __future__ import annotations

from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    REAL,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.config import get_settings


class Base(DeclarativeBase):
    pass


class Document(Base):
    """A source document, e.g. one consolidated text (tekst jednolity) of an act."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32))  # "act" | "interpretation" | "guide"
    key: Mapped[str] = mapped_column(String(64))  # stable id, e.g. "pit", "ryczalt"
    title: Mapped[str] = mapped_column(Text)
    short_name: Mapped[str] = mapped_column(String(128))  # used in citations: "ustawa o PIT"
    eli: Mapped[str | None] = mapped_column(String(64))  # e.g. "DU/2026/592"
    url: Mapped[str | None] = mapped_column(Text)
    consolidated_as_of: Mapped[date | None] = mapped_column(Date)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    content_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    chunks: Mapped[list[Chunk]] = relationship(back_populates="document", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("key", "valid_from", name="uq_documents_key_valid_from"),)


class Chunk(Base):
    """A retrievable unit; for acts: one ustęp (or one punkt of a long ustęp)."""

    __tablename__ = "chunks"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column(Integer)
    article: Mapped[str | None] = mapped_column(String(16))  # "30c"
    ref_path: Mapped[dict] = mapped_column(JSONB)  # {"art": "30c", "ust": "2", "pkt": "1"}
    ref_label: Mapped[str] = mapped_column(Text)  # "art. 30c ust. 2 pkt 1 ustawy o PIT"
    chapter: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    text_hash: Mapped[str] = mapped_column(String(64))
    search_tsv: Mapped[str | None] = mapped_column(TSVECTOR)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(get_settings().embedding_dim))
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    token_count: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)

    document: Mapped[Document] = relationship(back_populates="chunks")

    __table_args__ = (
        Index("ix_chunks_document_article", "document_id", "article"),
        Index("ix_chunks_search_tsv", "search_tsv", postgresql_using="gin"),
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )


class EmbeddingCache(Base):
    """Embeddings persisted as soon as they are computed (any model/dimension), so an ingestion interrupted by
    a provider quota resumes where it stopped instead of starting over."""

    __tablename__ = "embedding_cache"

    model: Mapped[str] = mapped_column(String(128), primary_key=True)
    text_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
