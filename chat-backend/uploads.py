"""Validated specification and raw packet attachments."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil

from pypdf import PdfReader
from fastapi import UploadFile

from chat_backend.store import document, Record, Store, uid, now


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 50 * 1024**2
    session_bytes: int = 200 * 1024**2
    seed_count: int = 10000

    def __post_init__(self) -> None:
        if min(self.file_bytes, self.session_bytes, self.seed_count) <= 0:
            raise ValueError('Upload limits must all be positive')

    @classmethod
    def environment(cls) -> Limits:
        return cls(**{key: int(os.environ.get('PEACH_CHAT_' + key.upper(), str(value)))
                      for key, value in vars(cls()).items()})


def prepare_spec(source: Path, directory: Path, suffix: str) -> None:
    if suffix == '.pdf':
        try:
            reader = PdfReader(source)
            pages = [page.extract_text() or '' for page in reader.pages]
        except Exception as error:
            raise ValueError('PDF cannot be parsed') from error
        if not any(page.strip() for page in pages):
            raise ValueError('Document has no searchable text; OCR is not supported')
        text = '\n\n'.join(f'[page {index}]\n{page}' for index, page in enumerate(pages, 1))
    else:
        text = source.read_text(encoding='utf-8-sig')
        if not text.strip():
            raise ValueError('Document has no searchable text')
    (directory / 'text.txt').write_text(text, encoding='utf-8')


async def upload(store: Store, session: str, kind: str, file: UploadFile, limits: Limits) -> Record:
    if kind not in {'spec', 'seed'}:
        raise ValueError('kind must be spec or seed')
    name = (file.filename or 'upload').replace('\\', '/').split('/')[-1]
    suffix = Path(name).suffix.lower()
    if kind == 'spec' and suffix not in {'.pdf', '.txt'}:
        raise ValueError('Specifications must be PDF or TXT')
    if kind == 'seed' and suffix != '.raw':
        raise ValueError('Seed packets must be .raw files')
    identifier = uid()
    directory = store.root / 'attachments' / session / identifier
    directory.mkdir(parents=True)
    source = directory / ('source' + suffix)
    size = 0
    digest = hashlib.sha256()
    try:
        with source.open('wb') as stream:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limits.file_bytes:
                    raise ValueError('File exceeds upload size limit')
                stream.write(chunk)
                digest.update(chunk)
        if size == 0:
            raise ValueError('Empty files are not supported')
        if kind == 'spec':
            await asyncio.to_thread(prepare_spec, source, directory, suffix)
        record: Record = document(id=identifier, session_id=session, kind=kind, name=name, size=size,
                              sha256=digest.hexdigest(), path=str(source), directory=str(directory),
                              created_at=now())
        with store.transaction() as db:
            existing = store.list('attachment', session, db)
            if sum(int(str(a['size'])) for a in existing) + size > limits.session_bytes:
                raise ValueError('Session upload size limit exceeded')
            if kind == 'seed' and sum(a['kind'] == 'seed' for a in existing) >= limits.seed_count:
                raise ValueError('Session seed count limit exceeded')
            store.save('attachment', record, db)
        return record
    except BaseException:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    finally:
        await file.close()
