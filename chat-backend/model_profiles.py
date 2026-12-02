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
from chat_backend.models import ModelConfig, ModelInfo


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
            db.execute("""CREATE TABLE IF NOT EXISTS named_models (
                name TEXT PRIMARY KEY, url TEXT NOT NULL,
                model TEXT NOT NULL, api_key TEXT NOT NULL)""")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def list(self) -> list[ModelInfo]:
        with closing(self._connect()) as db:
            rows = db.execute('SELECT name, url, model FROM named_models ORDER BY rowid')
            return [ModelInfo.model_validate(dict(row)) for row in rows]

    def save(self, body: ModelConfig) -> ModelInfo:
        name, model, url = body.name.strip(), body.model.strip(), normalize_url(body.url)
        if not name or not model:
            raise ValueError('Display name and model name are required')
        key = body.api_key.get_secret_value()
        if key and any(not 33 <= ord(char) <= 126 for char in key):
            raise ValueError('API key must contain visible ASCII characters only')
        with closing(self._connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            previous = db.execute('SELECT url, api_key FROM named_models WHERE name=?', (name,)).fetchone()
            if previous and previous['url'] == url and 'api_key' not in body.model_fields_set:
                key = previous['api_key']
            db.execute("""INSERT INTO named_models VALUES (?,?,?,?)
                          ON CONFLICT(name) DO UPDATE SET url=excluded.url,
                          model=excluded.model, api_key=excluded.api_key""", (name, url, model, key))
        return ModelInfo(name=name, url=url, model=model)

    def endpoint(self, name: str) -> ChatEndpoint:
        with closing(self._connect()) as db:
            row = db.execute('SELECT url, model, api_key FROM named_models WHERE name=?', (name,)).fetchone()
            if row is None:
                raise KeyError('Model not found')
            return ChatEndpoint(row['model'], row['url'], SecretStr(row['api_key']))
