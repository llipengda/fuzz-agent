"""Typed API contracts; persisted documents use the same JSON representation."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, SecretStr

RunStatus = Literal['starting', 'running', 'waiting_input', 'stopping', 'completed', 'failed', 'stopped', 'interrupted']
ACTIVE = {'starting', 'running', 'waiting_input', 'stopping'}


class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class EndpointConfig(Contract):
    url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=256)
    api_key: SecretStr = Field(default_factory=lambda: SecretStr(''), max_length=4096)


class ModelConfig(Contract):
    name: str = Field(min_length=1, max_length=128)
    generate: EndpointConfig
    embedding: EndpointConfig | None = None


class EndpointInfo(Contract):
    url: str
    model: str


class ModelInfo(Contract):
    name: str
    generate: EndpointInfo
    embedding: EndpointInfo | None = None


class UserMessage(Contract):
    text: str = Field(min_length=1, max_length=20000)
    name: str = Field(min_length=1, max_length=128)


class InputResponse(Contract):
    request_id: str
    value: str | bool | int | list[str] | None = None
    text: str = Field(default='', max_length=20000)


class StartRun(Contract):
    protocol: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    attachment_ids: list[str]
    instructions: str = Field(default='', max_length=20000)
    start_step: int | None = Field(default=None, ge=0, le=5)
    mode: Literal['fresh', 'resume', 'rerun'] = 'fresh'


class StepRequirement(Contract):
    step: int = Field(ge=0, le=5)
    text: str = Field(min_length=1, max_length=20000)
