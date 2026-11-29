"""Pydantic models for /api/chat (mirrors docs/api-contract.md) and the agent loop."""
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------- request ----------

class StudentProfile(ApiModel):
    entry_term: str = ""
    grad_year: Optional[int] = None
    catalog_year: Optional[str] = None
    majors: list[str] = Field(default_factory=list)
    track: Optional[str] = None
    minors: list[str] = Field(default_factory=list)
    completed_courses: list[str] = Field(default_factory=list)


class ChatTurn(ApiModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class ChatRequest(ApiModel):
    profile: StudentProfile
    messages: list[ChatTurn] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def last_is_user(self):
        if self.messages[-1].role != "user":
            raise ValueError("The last message must be from the user")
        return self


# ---------- response ----------

class Citation(ApiModel):
    title: str
    url: str
    last_updated: Optional[str] = None
    accessed: Optional[str] = None
    catalog_year: Optional[str] = None


ProfileField = Literal["completed_courses", "majors", "minors", "track",
                       "catalog_year", "grad_year", "entry_term"]
LIST_FIELDS = {"completed_courses", "majors", "minors"}


class ProfileUpdate(ApiModel):
    field: ProfileField
    op: Literal["add", "remove", "set"]
    value: Union[str, int]
    reason: str

    @model_validator(mode="after")
    def op_matches_field(self):
        if self.field in LIST_FIELDS and self.op == "set":
            raise ValueError(f"{self.field} is a list; use add/remove")
        if self.field not in LIST_FIELDS and self.op != "set":
            raise ValueError(f"{self.field} is a single value; use set")
        return self


class ChatResponse(ApiModel):
    reply: str
    citations: list[Citation] = Field(default_factory=list)
    profile_updates: list[ProfileUpdate] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


# ---------- agent loop (Figure 3 in the proposal) ----------

class ToolCallInfo(ApiModel):
    id: str
    name: str
    arguments: str  # raw JSON string from the model


class AgentStep(ApiModel):
    """One model response inside the agent loop."""
    status: Literal["intermediate", "final"]
    finish_reason: Literal["tool_calls", "stop", "length", "content_filter"]
    content: Optional[str] = None
    tool_calls: list[ToolCallInfo] = Field(default_factory=list)

    @model_validator(mode="after")
    def status_matches_contents(self):
        if self.status == "intermediate" and not self.tool_calls:
            raise ValueError("An intermediate step must request at least one tool call")
        if self.status == "final" and self.tool_calls:
            raise ValueError("A final step cannot request tool calls")
        return self