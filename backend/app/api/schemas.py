from typing import Literal

from pydantic import BaseModel, Field


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=20)
    session_id: str | None = Field(default=None, max_length=128)
    stream: bool = True


class SourceOut(BaseModel):
    n: int
    chunk_id: int
    ref_label: str
    text: str
    document_title: str
    url: str | None
    cited: bool


class ToolCallOut(BaseModel):
    name: str
    arguments: dict
    result: dict


class NumericCheckOut(BaseModel):
    passed: bool
    checked: int
    ungrounded: list[str]


class LegalRefCheckOut(BaseModel):
    passed: bool
    checked: int
    unverified: list[str]


class GuardOut(BaseModel):
    label: str
    reason: str
    source: str


class ChatResponse(BaseModel):
    answer: str
    sources: list[SourceOut]
    cited: list[int]
    invalid_citations: list[int]
    tool_calls: list[ToolCallOut] = []
    numeric_check: NumericCheckOut | None = None
    legal_ref_check: LegalRefCheckOut | None = None
    guard: GuardOut | None = None
    warnings: list[str] = []
    disclaimer: str
    trace_id: str | None


class SourceDetail(BaseModel):
    chunk_id: int
    ref_label: str
    chapter: str | None
    text: str
    document_title: str
    document_short_name: str
    url: str | None
    consolidated_as_of: str | None


class FeedbackRequest(BaseModel):
    trace_id: str = Field(min_length=8, max_length=64)
    value: Literal[1, -1]
    comment: str | None = Field(default=None, max_length=2000)
