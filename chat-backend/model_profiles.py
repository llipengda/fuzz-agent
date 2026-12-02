"""Shared Web model profiles and their private credential storage."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import sqlite3
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from core.chat_endpoint import ChatEndpoint
from core.embedding_endpoint import EmbeddingEndpoint
from chat_backend.models import EndpointInfo, ModelConfig, ModelInfo


def normalize_url(value: str) -> str:
    try:
        parts = urlsplit(value.strip())
        if (parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username is not None
                or parts.password is not None or '?' in value or '#' in value or '\\' in value
                or any(char.isspace() or ord(char) < 32 for char in value.strip())):
            raise ValueError
        url = httpx.URL(value.strip())
        return str(url).rstrip('/')
    except (ValueError, httpx.InvalidURL):
        raise ValueError('Model URL must be an HTTP(S) API base URL without credentials, query or fragment') from None


class ModelProfiles:
    def __init__(self, root: Path) -> None:
        self.path = root / 'models.sqlite3'
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("""CREATE TABLE IF NOT EXISTS named_models (
                name TEXT PRIMARY KEY, url TEXT NOT NULL,
                model TEXT NOT NULL, api_key TEXT NOT NULL,
                embedding_url TEXT, embedding_model TEXT, embedding_api_key TEXT)""")
            columns = {row['name'] for row in db.execute('PRAGMA table_info(named_models)')}
            for column in ('embedding_url', 'embedding_model', 'embedding_api_key'):
                if column not in columns:
                    db.execute(f'ALTER TABLE named_models ADD COLUMN {column} TEXT')

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def list(self) -> list[ModelInfo]:
        with closing(self._connect()) as db:
            rows = db.execute('SELECT name, url, model, embedding_url, embedding_model FROM named_models ORDER BY rowid')
            return [ModelInfo(
                name=row['name'], generate=EndpointInfo(url=row['url'], model=row['model']),
                embedding=EndpointInfo(url=row['embedding_url'], model=row['embedding_model'])
                if row['embedding_url'] is not None else None,
            ) for row in rows]

    def save(self, body: ModelConfig) -> ModelInfo:
        name, model, url = body.name.strip(), body.generate.model.strip(), normalize_url(body.generate.url)
        if not name or not model:
            raise ValueError('Display name and model name are required')
        key = body.generate.api_key.get_secret_value()
        if key and any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError('API key must contain visible ASCII characters only')
        embedding_url: str | None = None
        embedding_model: str | None = None
        embedding_key: str | None = None
        if body.embedding is not None:
            embedding_url = normalize_url(body.embedding.url)
            embedding_model = body.embedding.model.strip()
            if not embedding_model:
                raise ValueError('Embedding model name is required')
            embedding_key = body.embedding.api_key.get_secret_value()
            if embedding_key and any(not 33 <= ord(char) <= 126 for char in embedding_key):
                raise ValueError('Embedding API key must contain visible ASCII characters only')
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT url, api_key, embedding_url, embedding_model, embedding_api_key FROM named_models WHERE name=?', (name,)).fetchone()
            if previous and previous['url'] == url and 'api_key' not in body.generate.model_fields_set:
                key = previous['api_key']
            if previous and 'embedding' not in body.model_fields_set:
                embedding_url = previous['embedding_url']
                embedding_model = previous['embedding_model']
                embedding_key = previous['embedding_api_key']
            elif (previous and body.embedding is not None
                  and previous['embedding_url'] == embedding_url
                  and 'api_key' not in body.embedding.model_fields_set):
                embedding_key = previous['embedding_api_key']
            if embedding_url is None or embedding_model is None:
                raise ValueError('Embedding configuration is required')
            db.execute("""INSERT INTO named_models
                          (name, url, model, api_key, embedding_url, embedding_model, embedding_api_key)
                          VALUES (?,?,?,?,?,?,?)
                          ON CONFLICT(name) DO UPDATE SET url=excluded.url,
                          model=excluded.model, api_key=excluded.api_key,
                          embedding_url=excluded.embedding_url, embedding_model=excluded.embedding_model,
                          embedding_api_key=excluded.embedding_api_key""",
                       (name, url, model, key, embedding_url, embedding_model, embedding_key))
        embedding = EndpointInfo(url=embedding_url, model=embedding_model)
        return ModelInfo(name=name, generate=EndpointInfo(url=url, model=model), embedding=embedding)

    def endpoint(self, name: str) -> ChatEndpoint:
        with closing(self._connect()) as db:
            row = db.execute('SELECT url, model, api_key, embedding_url, embedding_model, embedding_api_key FROM named_models WHERE name=?', (name,)).fetchone()
            if row is None:
                raise KeyError('Model not found')
            if row['embedding_url'] is None:
                raise ValueError('Embedding configuration is required')
            embedding = EmbeddingEndpoint(row['embedding_model'], row['embedding_url'], SecretStr(row['embedding_api_key']))
            return ChatEndpoint(row['model'], row['url'], SecretStr(row['api_key']), embedding=embedding)
