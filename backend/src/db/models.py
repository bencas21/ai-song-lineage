from datetime import datetime
from decimal import Decimal
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Node(Base):
    __tablename__ = "nodes"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str] = mapped_column(Text)
    artist: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    album: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, default="song")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)
    genres: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Keep Song as an alias for backward compatibility in code that references it.
Song = Node


class Element(Base):
    __tablename__ = "elements"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    embedding: Mapped[Any | None] = mapped_column(Vector(3072), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NodeElement(Base):
    __tablename__ = "node_elements"

    node_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("nodes.id", ondelete="CASCADE"), primary_key=True
    )
    element_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("elements.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Keep SongElement as an alias for backward compatibility.
SongElement = NodeElement


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    song_title: Mapped[str] = mapped_column(Text)
    song_artist: Mapped[str] = mapped_column(Text)
    song_year_hint: Mapped[int | None] = mapped_column(Integer, nullable=True)
    submitter: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, default="queued")
    decomposer_output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    researcher_output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    validator_output: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    integrator_diff: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    editor_verdict: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    research_context: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cost_usd_total: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal("0"))
    cost_usd_by_agent: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    failed_stage: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LineageEdge(Base):
    __tablename__ = "lineage_edges"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    from_node_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("nodes.id"))
    from_element_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("elements.id"), nullable=True
    )
    to_node_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("nodes.id"))
    to_element_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("elements.id"), nullable=True
    )
    edge_type: Mapped[str] = mapped_column(Text)
    confidence: Mapped[str] = mapped_column(Text, default="medium")
    is_contested: Mapped[bool] = mapped_column(Boolean, default=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    submission_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("submissions.id"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EdgeSource(Base):
    __tablename__ = "edge_sources"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    edge_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("lineage_edges.id", ondelete="CASCADE")
    )
    url: Mapped[str] = mapped_column(Text)
    source_type: Mapped[str] = mapped_column(Text)
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    publication: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    validator_status: Mapped[str] = mapped_column(Text, default="unverified")
    validator_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentRun(Base):
    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    submission_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("submissions.id", ondelete="CASCADE"), nullable=True
    )
    agent_name: Mapped[str] = mapped_column(Text)
    model: Mapped[str] = mapped_column(Text)
    input_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(8, 4), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
