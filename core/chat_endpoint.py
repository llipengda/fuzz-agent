"""Connection options for an explicitly selected OpenAI-compatible chat model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

import httpx
from pydantic import SecretStr

from core.embedding_endpoint import EmbeddingEndpoint


class ChatEndpointOptions(TypedDict, total=False):
    base_url: str
    api_key: SecretStr
    openai_proxy: str
    http_client: httpx.Client
    http_async_client: httpx.AsyncClient
    use_responses_api: bool


@dataclass(frozen=True)
class ChatEndpoint:
    model: str
    url: str
    api_key: SecretStr
    embedding: EmbeddingEndpoint | None = None

    def options(self) -> ChatEndpointOptions:
        has_key = bool(self.api_key.get_secret_value())

        def prepare(request: httpx.Request) -> None:
            if not has_key:
                request.headers.pop('Authorization', None)
            # The SDK populates these headers from the service's default environment.
            request.headers.pop('OpenAI-Organization', None)
            request.headers.pop('OpenAI-Project', None)

        async def prepare_async(request: httpx.Request) -> None:
            prepare(request)

        return {
            'base_url': self.url,
            # OpenAI's client requires a nonempty key even on unauthenticated servers.
            'api_key': self.api_key if has_key else SecretStr('no-key'),
            'openai_proxy': '',
            'http_client': httpx.Client(follow_redirects=False, trust_env=False, event_hooks={'request': [prepare]}),
            'http_async_client': httpx.AsyncClient(follow_redirects=False, trust_env=False, event_hooks={'request': [prepare_async]}),
            'use_responses_api': False,
        }


# Set once in the isolated worker before creating the pipeline or any agents.
# Includes embedding settings so later profile edits do not affect this run.
worker_chat_endpoint: ChatEndpoint | None = None
