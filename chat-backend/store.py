"""Small transactional document store and replayable event stream."""
from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Generator
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import cast
from uuid import uuid4

from core.interaction import JSON

Record = dict[str, JSON]



def json_value(value: object) -> JSON:
    """Normalize concrete collections into the invariant recursive JSON type."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in cast(list[object], value)]
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in cast(dict[str, object], value).items()}
    raise TypeError(f'Not JSON serializable: {type(value).__name__}')


def document(**fields: object) -> Record:
    return {key: json_value(value) for key, value in fields.items()}


def array(value: JSON) -> list[JSON]:
    if not isinstance(value, list):
        raise TypeError('Expected JSON array')
    return value


def objects(value: JSON) -> list[Record]:
    result: list[Record] = []
    for item in array(value):
        if not isinstance(item, dict):
            raise TypeError('Expected JSON objects')
        result.append(item)
    return result


def strings(value: JSON) -> list[str]:
    return [str(item) for item in array(value)]


def uid() -> str:
    return uuid4().hex


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / 'sessions.sqlite3'
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS documents (
                    kind TEXT NOT NULL, id TEXT NOT NULL, session_id TEXT NOT NULL,
                    data TEXT NOT NULL, PRIMARY KEY(kind,id));
                CREATE INDEX IF NOT EXISTS by_session ON documents(kind,session_id);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    type TEXT NOT NULL, time TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS event_session ON events(session_id,id);
            ''')

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection]:
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def put(self, kind: str, record: Record, db: sqlite3.Connection) -> None:
        db.execute('INSERT INTO documents VALUES(?,?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data',
                   (kind, record['id'], record['session_id'], json.dumps(record, ensure_ascii=False)))

    def get(self, kind: str, identifier: str, db: sqlite3.Connection | None = None) -> Record:
        if db is None:
            with self.connect() as connection:
                return self.get(kind, identifier, connection)
        row = db.execute('SELECT data FROM documents WHERE kind=? AND id=?', (kind, identifier)).fetchone()
        if row is None:
            raise KeyError(f'{kind} not found')
        return cast(Record, json.loads(row['data']))

    def list(self, kind: str, session: str | None = None, db: sqlite3.Connection | None = None) -> list[Record]:
        if db is None:
            with self.connect() as connection:
                return self.list(kind, session, connection)
        query = 'SELECT data FROM documents WHERE kind=?'
        args = [kind]
        if session is not None:
            query += ' AND session_id=?'
            args.append(session)
        query += ' ORDER BY rowid'
        return [cast(Record, json.loads(row['data'])) for row in db.execute(query, args)]

    def event(self, session: str, kind: str, payload: Record, db: sqlite3.Connection) -> None:
        db.execute('INSERT INTO events(session_id,type,time,payload) VALUES(?,?,?,?)',
                   (session, kind, now(), json.dumps(payload, ensure_ascii=False)))

    def save(self, kind: str, record: Record, db: sqlite3.Connection) -> None:
        self.put(kind, record, db)
        self.event(str(record['session_id']), kind, record, db)

    def message(self, session: str, role: str, text: str, **fields: JSON) -> Record:
        record: Record = dict(id=uid(), session_id=session, role=role, text=text, created_at=now(), **fields)
        with self.transaction() as db:
            self.save('message', record, db)
        return record

    def events(self, session: str, after: int) -> list[Record]:
        with self.connect() as db:
            return [dict(event_id=row['id'], session_id=session, type=row['type'], time=row['time'],
                         payload=json.loads(row['payload']))
                    for row in db.execute('SELECT * FROM events WHERE session_id=? AND id>? ORDER BY id LIMIT 250', (session, after))]
