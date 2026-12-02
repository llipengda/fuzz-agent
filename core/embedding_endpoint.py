"""Connection options for an explicitly selected embedding model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TypedDict

import httpx
from pydantic import SecretStr


class EmbeddingEndpointOptions(TypedDict):
    base_url: str
    api_key: SecretStr
    openai_proxy: str
    openai_api_type: str
    http_client: httpx.Client
    http_async_client: httpx.AsyncClient
    check_embedding_ctx_length: bool
    chunk_size: int


@dataclass(frozen=True)
class EmbeddingEndpoint:
    model: str
    url: str
    api_key: SecretStr

    def options(self) -> EmbeddingEndpointOptions:
        has_key = bool(self.api_key.get_secret_value())

        def prepare(request: httpx.Request) -> None:
            if not has_key:
                request.headers.pop('Authorization', None)
            request.headers.pop('OpenAI-Organization', None)
            request.headers.pop('OpenAI-Project', None)

        async def prepare_async(request: httpx.Request) -> None:
            prepare(request)

        return {
            'base_url': self.url,
            'api_key': self.api_key if has_key else SecretStr('no-key'),
            'openai_proxy': '',
            'openai_api_type': 'openai',
            'http_client': httpx.Client(follow_redirects=False, trust_env=False, event_hooks={'request': [prepare]}),
            'http_async_client': httpx.AsyncClient(follow_redirects=False, trust_env=False, event_hooks={'request': [prepare_async]}),
            # RFCs are already chunked; compatible servers must receive text, not OpenAI token IDs.
            'check_embedding_ctx_length': False,
            # Bound batches of 800-character RFC chunks even without token-based splitting.
            'chunk_size': 64,
        }
