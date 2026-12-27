"""Literature and engineering-knowledge record models."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class EvidenceType(str, Enum):
    MANUFACTURER_CONFIRMED = "MANUFACTURER_CONFIRMED"
    PAPER_EXPERIMENT = "PAPER_EXPERIMENT"
    PAPER_SIMULATION = "PAPER_SIMULATION"
    THEORY = "THEORY"
    ENGINEERING_ASSUMPTION = "ENGINEERING_ASSUMPTION"
    ESTIMATED_DIGITIZATION = "ESTIMATED_DIGITIZATION"  # 估读数据
    PENDING_VALIDATION = "PENDING_VALIDATION"
    SIMULATION = "SIMULATION"
    INDUSTRY_PRESENTATION = "INDUSTRY_PRESENTATION"
    REVIEW = "REVIEW"


class KnowledgeStatus(str, Enum):
    CATALOGED = "CATALOGED"
    ABSTRACT_ONLY = "ABSTRACT_ONLY"
    FULLTEXT_READ = "FULLTEXT_READ"
    DISTILLED = "DISTILLED"
    REPRODUCED = "REPRODUCED"
    VALIDATED_INTERNAL = "VALIDATED_INTERNAL"
    VALIDATED_EXTERNAL = "VALIDATED_EXTERNAL"
    REJECTED = "REJECTED"
    SUPERSEDED = "SUPERSEDED"


class LiteratureAttachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attachment_key: str
    path: str | None = None
    content_type: str | None = None
    exists: bool = False
    size_bytes: int | None = None
    sha256: str | None = None


class LiteratureRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    record_id: str
    zotero_item_id: int | None = None
    zotero_key: str | None = None
    item_type: str | None = None
    title: str
    authors: list[str] = Field(default_factory=list)
    date: str | None = None
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    url: str | None = None
    abstract: str | None = None
    collections: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    attachments: list[LiteratureAttachment] = Field(default_factory=list)
    fulltext_available: bool = False
    evidence_status: KnowledgeStatus = KnowledgeStatus.CATALOGED
    research_topics: list[str] = Field(default_factory=list)
    source_database: str = "Zotero (read-only)"
    created_at: str = Field(default_factory=_now)


class ExtractedKnowledge(BaseModel):
    """Structured distillation of one paper / source.

    Values not present in the source must be recorded as null, not guessed.
    """

    model_config = ConfigDict(extra="forbid")

    record_id: str
    title: str
    doi: str | None = None
    source_locator: str
    research_object: str | None = None
    physical_structure: str | None = None
    geometric_parameters: dict[str, Any] = Field(default_factory=dict)
    material_parameters: dict[str, Any] = Field(default_factory=dict)
    frequency_hz: float | None = None
    excitation_conditions: str | None = None
    governing_equations: list[str] = Field(default_factory=list)
    simulation_method: str | None = None
    boundary_conditions: str | None = None
    experimental_method: str | None = None
    original_results: dict[str, Any] = Field(default_factory=dict)
    chart_data_note: str | None = None
    applicable_range: str | None = None
    limitations: list[str] = Field(default_factory=list)
    reproducibility: str | None = None
    evidence_type: EvidenceType = EvidenceType.PAPER_SIMULATION
    status: KnowledgeStatus = KnowledgeStatus.FULLTEXT_READ
    page_or_section_refs: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_now)


class EngineeringKnowledgeEntry(BaseModel):
    """One traceable engineering knowledge record for M02."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str
    title: str
    category: str
    statement: str
    formula: str | None = None
    variables: dict[str, str] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    units: str | None = None
    applicable_range: str | None = None
    source_ref: str
    source_doi: str | None = None
    evidence_type: EvidenceType
    validation_status: KnowledgeStatus
    related_modules: list[str] = Field(default_factory=list)
    version: str = "0.1.0"
    created_at: str = Field(default_factory=_now)


class ReproductionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reproduction_id: str
    literature_record_id: str
    title: str
    doi: str | None = None
    case_name: str
    inputs: dict[str, Any]
    outputs_local: dict[str, Any]
    outputs_published: dict[str, Any]
    comparisons: list[dict[str, Any]]
    discrepancies: list[str] = Field(default_factory=list)
    error_sources: list[str] = Field(default_factory=list)
    status: str  # REPRODUCED | PARTIAL | FAILED
    evidence_type: EvidenceType = EvidenceType.PAPER_SIMULATION
    artifacts: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=_now)
