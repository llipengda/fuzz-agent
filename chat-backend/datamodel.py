"""Read-only XML previews from the Web worker."""
from __future__ import annotations

import sqlite3

from core.datamodel_preview import PacketDataModel
from chat_backend.store import Record, Store, document, objects


def latest_datamodels(store: Store, session: str, db: sqlite3.Connection) -> list[Record]:
    try:
        return objects(store.get('datamodel', session, db)['models'])
    except KeyError:
        return []


def clear_datamodel(store: Store, session: str, db: sqlite3.Connection) -> None:
    removed = db.execute("DELETE FROM documents WHERE kind='datamodel' AND id=?", (session,))
    if removed.rowcount:
        store.event(session, 'datamodel', {}, db)


def publish_datamodels(store: Store, run: Record, models: list[PacketDataModel], db: sqlite3.Connection,
                       *, validated: bool, replace: bool = False) -> None:
    session = str(run['session_id'])
    current = latest_datamodels(store, session, db)
    if replace and {str(item['packet_type']) for item in current} - {item['packet_type'] for item in models}:
        clear_datamodel(store, session, db)
        current = []
    by_type = {str(item['packet_type']): item for item in current}
    for model in models:
        preview = document(packet_type=model['packet_type'], xml=model['xml'], validated=validated)
        if by_type.get(model['packet_type']) == preview:
            continue
        by_type[model['packet_type']] = preview
        store.put('datamodel', document(id=session, session_id=session, models=list(by_type.values())), db)
        store.event(session, 'datamodel', preview, db)
