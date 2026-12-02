"""Public chat fields shared by the session snapshot and event stream."""
from __future__ import annotations

from pathlib import PurePosixPath
from typing import cast

from core.interaction import JSON
from chat_backend.datamodel import latest_datamodels
from chat_backend.store import Record, Store


def attachment(item: Record) -> Record:
    return {key: item[key] for key in ('id', 'name', 'kind')}


def artifact(item: Record) -> str:
    return PurePosixPath(str(item['name'])).name


def message(item: Record) -> Record:
    result = {key: item[key] for key in ('id', 'role', 'text')}
    status = item.get('agent_status') if item['role'] == 'user' else item.get('status')
    if status is not None:
        result['status'] = status
    if item.get('kind') == 'stage_summary':
        result['summary'] = True
    return result


def run(item: Record) -> Record:
    result = {key: item[key] for key in ('id', 'protocol', 'status')}
    if item.get('activity'):
        result['activity'] = item['activity']
    if item.get('current_step') in (1, 3) and item.get('progress') is not None:
        result['progress'] = item['progress']
    return result


def datamodel_preview(item: Record) -> Record | None:
    return {key: item[key] for key in ('packet_type', 'xml', 'validated')} if 'xml' in item else None


def snapshot(store: Store, session: str) -> Record:
    return stream_snapshot(store, session)[0]


def stream_snapshot(store: Store, session: str) -> tuple[Record, int]:
    """Read public state and its internal event position in one transaction."""
    with store.transaction() as db:
        cursor = db.execute('SELECT COALESCE(MAX(id),0) FROM events WHERE session_id=?', (session,)).fetchone()[0]
        runs = store.list('run', session, db)
        datamodels = latest_datamodels(store, session, db)
        artifacts = store.list('artifact', session, db)
        return {
            'messages': cast(list[JSON], [message(item) for item in store.list('message', session, db) if not item.get('superseded')]),
            'attachments': cast(list[JSON], [attachment(item) for item in store.list('attachment', session, db)]),
            'run': run(runs[-1]) if runs else None,
            'datamodels': cast(list[JSON], [datamodel_preview(item) for item in datamodels]),
            'artifact': artifact(artifacts[-1]) if artifacts else None,
        }, cursor


def event(record: Record) -> Record | None:
    kind, item = record['type'], cast(Record, record['payload'])
    if kind == 'message':
        if item.get('superseded'):
            return {'type': 'message_removed', 'payload': {'id': item['id']}}
        return {'type': kind, 'payload': message(item)}
    if kind == 'run':
        return {'type': kind, 'payload': run(item)}
    if kind == 'attachment':
        return {'type': kind, 'payload': attachment(item)}
    if kind == 'attachment_deleted':
        return {'type': kind, 'payload': {'id': item['id']}}
    if kind == 'artifact' and item.get('kind') == 'bundle':
        return {'type': kind, 'payload': artifact(item)}
    if kind == 'datamodel':
        return {'type': kind, 'payload': datamodel_preview(item)}
    return None
