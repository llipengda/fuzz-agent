# pyright: reportUnusedFunction=false
"""HTTP transport for the TestSec Web module."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from core.config import load_env
from core.run_lock import ROOT
from chat_backend import wire
from chat_backend.agent import AgentQueue, Responder
from chat_backend.models import ModelConfig, ModelInfo, UserMessage
from chat_backend.service import Conflict, Sessions
from chat_backend.store import Store, array
from chat_backend.uploads import Limits, upload
from chat_backend.body_limit import UploadBodyLimit, UploadBodyTooLarge


def create_app(data_root: Path | None = None, *, responder: Responder | None = None,
               worker_module: str = 'chat_backend.worker') -> FastAPI:
    load_env()
    store = Store(data_root or Path(os.environ.get('PEACH_CHAT_DATA_DIR', ROOT / '.cache' / 'peach-chat')))
    service = Sessions(store, worker_module=worker_module)
    queue = AgentQueue(service, responder)
    limits = Limits.environment()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        lease = (store.root / 'service.lock').open('a+')
        try:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lease.close()
            raise RuntimeError('Only one API service may own this data directory') from None
        service.recover()
        queue.start()
        try:
            yield
        finally:
            queue.closed = True
            await asyncio.to_thread(service.close)
            await asyncio.to_thread(queue.close)
            lease.close()

    app = FastAPI(title='Peach Conversation API', lifespan=lifespan)
    app.add_middleware(UploadBodyLimit, maximum=limits.file_bytes + 1024 * 1024)
    app.state.service, app.state.store, app.state.queue = service, store, queue

    @app.exception_handler(KeyError)
    async def not_found(request: Request, error: KeyError):
        return JSONResponse(status_code=404, content={'detail': str(error)})

    @app.exception_handler(Conflict)
    async def conflict(request: Request, error: Conflict):
        return JSONResponse(status_code=409, content={'detail': str(error)})

    @app.exception_handler(ValueError)
    async def bad_request(request: Request, error: ValueError):
        return JSONResponse(status_code=400, content={'detail': str(error)})

    @app.exception_handler(UploadBodyTooLarge)
    async def oversized(request: Request, error: UploadBodyTooLarge):
        return JSONResponse(status_code=413, content={'detail': str(error)})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        if getattr(request.scope.get('route'), 'name', None) == 'save_model':
            # Request validation can include raw inputs or unknown field names.
            return JSONResponse(status_code=422, content={'detail': 'Invalid model configuration'})
        return await request_validation_exception_handler(request, error)

    def existing(session_id: str) -> str:
        store.get('session', session_id)
        return session_id

    prefix = '/api'

    @app.get(prefix + '/models')
    def list_models() -> list[ModelInfo]:
        return service.models.list()

    @app.post(prefix + '/models')
    def save_model(body: ModelConfig) -> ModelInfo:
        return service.models.save(body)

    @app.put(prefix + '/sessions/{session_id}')
    def open_session(session_id: str):
        service.open(session_id)
        return wire.snapshot(store, session_id)

    @app.post(prefix + '/sessions/{session_id}/messages', status_code=202)
    def message(body: UserMessage, session: str = Depends(existing)):
        result = service.submit_message(session, body)
        queue.enqueue(session)
        return {'id': result['id']}

    @app.post(prefix + '/sessions/{session_id}/attachments', status_code=201)
    async def attachment(session: str = Depends(existing), kind: str = Form(), file: UploadFile = File()):
        result = await upload(store, session, kind, file, limits)
        return wire.attachment(result)

    @app.delete(prefix + '/sessions/{session_id}/attachments/{attachment_id}', status_code=204)
    def delete_attachment(attachment_id: str, session: str = Depends(existing)):
        with service.mutex, store.transaction() as db:
            record = store.get('attachment', attachment_id, db)
            if record['session_id'] != session:
                raise HTTPException(404, 'Attachment not found')
            if any(attachment_id in array(r['attachment_ids']) for r in store.list('run', session, db)):
                raise Conflict('Attachment is referenced by a run')
            db.execute('DELETE FROM documents WHERE kind=? AND id=?', ('attachment', attachment_id))
            store.event(session, 'attachment_deleted', {'id': attachment_id}, db)
        shutil.rmtree(str(record['directory']))

        return Response(status_code=204)

    @app.post(prefix + '/sessions/{session_id}/stop', status_code=204)
    def stop(session: str = Depends(existing)):
        service.stop(session)
        return Response(status_code=204)

    @app.get(prefix + '/sessions/{session_id}/artifact')
    def artifact(session: str = Depends(existing)):
        record = service.latest_bundle(session)
        path = Path(str(record['path']))
        archive = store.root / 'runs' / str(record['run_id']) / 'archive'
        if path.is_symlink() or not path.resolve().is_relative_to(archive.resolve()) or not path.is_file():
            raise HTTPException(404, 'Artifact not found')
        return FileResponse(path, filename=Path(str(record['name'])).name, media_type='application/zip')

    @app.get(prefix + '/sessions/{session_id}/events')
    async def events(request: Request, session: str = Depends(existing)):
        async def stream():
            state, cursor = await asyncio.to_thread(wire.stream_snapshot, store, session)
            yield f'data: {json.dumps({"type": "snapshot", "payload": state}, ensure_ascii=False)}\n\n'
            idle = 0
            while not await request.is_disconnected():
                batch = await asyncio.to_thread(store.events, session, cursor)
                for event in batch:
                    cursor = int(str(event['event_id']))
                    payload = wire.event(event)
                    if payload is not None:
                        yield f'data: {json.dumps(payload, ensure_ascii=False)}\n\n'
                if batch:
                    idle = 0
                    continue
                idle += 1
                if idle % 30 == 0:
                    yield ': heartbeat\n\n'
                await asyncio.sleep(.1)
        return StreamingResponse(stream(), media_type='text/event-stream', headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})

    return app
