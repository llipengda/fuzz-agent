"""Worker bridge: chat owns scheduling, summaries and user checkpoints."""
from __future__ import annotations

import threading
import time
import json
import logging
import sqlite3
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import cast

from core.interaction import JSON, PipelineStopped
from core.datamodel_preview import compile_family_datamodels, split_packet_datamodels
from core.run_lock import ROOT
from chat_backend.datamodel import clear_datamodel, publish_datamodels
from chat_backend.store import document, Record, Store, uid, now, array
from chat_backend.workflow import CHECKPOINTS, STEP_NAMES, WORKING


class WebInteraction:
    def __init__(self, store: Store, run_id: str, repo: Path = ROOT) -> None:
        self.store, self.run_id = store, run_id
        self.repo = repo
        self.session = str(store.get('run', run_id)['session_id'])
        self.stage_id: str | None = None
        self.lock = threading.RLock()

    def agent_instructions(self) -> str:
        return ''

    def check_cancelled(self) -> None:
        run = self.store.get('run', self.run_id)
        if run['status'] not in {'starting', 'running', 'waiting_input'}:
            raise PipelineStopped()

    def _wait(self, identifier: str) -> JSON:
        while True:
            self.check_cancelled()
            job = self.store.get('dispatch', identifier)
            if job['status'] == 'completed':
                return job.get('value')
            if job['status'] in {'failed', 'interrupted'}:
                raise RuntimeError(str(job.get('error', '生成调度已中断。')))
            time.sleep(.1)

    def _job(self, kind: str, payload: Record) -> Record:
        return document(id=uid(), session_id=self.session, run_id=self.run_id, stage_id=self.stage_id,
                        kind=kind, payload=payload, status='queued', created_at=now())

    def emit(self, kind: str, payload: Record) -> None:
        self.check_cancelled()
        if kind == 'datamodel_family':
            self._publish_family(str(payload['family_id']))
            return
        job: Record | None = None
        with self.lock, self.store.transaction() as db:
            run = self.store.get('run', self.run_id, db)
            if run['status'] not in {'starting', 'running', 'waiting_input'}:
                raise PipelineStopped()
            if kind == 'datamodel_compiled':
                self._publish_compiled(run, db, validated=False)
            elif kind == 'step_start':
                index = int(str(payload['index']))
                for collection in ('stage', 'message'):
                    for prior in self.store.list(collection, self.session, db):
                        if prior.get('run_id') == self.run_id and isinstance(prior.get('step'), int) and int(str(prior['step'])) >= index:
                            prior['superseded'] = True
                            self.store.save(collection, prior, db) if collection == 'message' else self.store.put(collection, prior, db)
                stage = document(id=uid(), session_id=self.session, run_id=self.run_id, step=index,
                                 title=STEP_NAMES[index], status='running', evidence=[], created_at=now())
                self.stage_id = str(stage['id'])
                self.store.put('stage', stage, db)
                run.update(current_step=index, status='running', activity=WORKING[index],
                           progress=None, progress_scope=None,
                           confirmed_steps=[v for v in array(run.get('confirmed_steps', [])) if isinstance(v, int) and v < index])
                self.store.save('run', run, db)
            elif kind == 'progress' and payload.get('step') == run.get('current_step'):
                percent = payload.get('percent')
                scope = str(payload['text'])
                previous = int(str(run.get('progress') or 0)) if run.get('progress_scope') == scope else 0
                run['progress'] = None
                if isinstance(percent, int) and not isinstance(percent, bool):
                    run['progress'] = max(previous, min(100, max(0, percent)))
                run.update(activity=scope, progress_scope=scope)
                self.store.save('run', run, db)
            elif kind == 'agent_start' and run.get('current_step') in {0, 1, 2, 3, 4}:
                index = run['current_step']
                title = str(payload.get('title', '')).lower()
                if index == 0:
                    activity = '正在分析协议规范，识别报文类型与通信规则…'
                elif index == 1:
                    if 'custom' in title:
                        activity = '正在准备协议所需的特殊数据类型…'
                    elif 'repair' in title:
                        activity = '正在检查并修复 DataModel 的整合结果…'
                    else:
                        activity = str(run['activity'])
                elif index == 2:
                    activity = '正在诊断数据包解析结果…' if 'diagnos' in title else '正在修复 DataModel，随后将重新校验…'
                elif index == 3:
                    activity = '正在检查并修复生成的变异器…' if 'repair' in title else str(run['activity'])
                else:
                    activity = '正在修复变异器，随后将重新校验…'
                if activity != run.get('activity'):
                    run.update(progress=None, progress_scope=None)
                run['activity'] = activity
                self.store.save('run', run, db)
            elif self.stage_id:
                stage = self.store.get('stage', self.stage_id, db)
                if kind in {'step_end', 'step_error', 'step_skip'}:
                    stage['status'] = {'step_end': 'completed', 'step_error': 'failed', 'step_skip': 'skipped'}[kind]
                    stage['packet_types'] = payload.get('packet_types', run.get('packet_types', []))
                    if payload.get('error'):
                        stage['error'] = payload['error']
                    self.store.put('stage', stage, db)
                    if kind == 'step_end' and stage['step'] in {1, 2}:
                        self._publish_compiled(run, db, validated=stage['step'] == 2)
                    run.update(activity='正在整理阶段结果…', progress=None, packet_types=stage['packet_types'])
                    self.store.save('run', run, db)
                    job = self._job('summary', {})
                    self.store.put('dispatch', job, db)
                else:
                    # Evidence is private to the coordinator, never a chat message/event.
                    evidence = array(stage.get('evidence', []))
                    evidence.append(document(type=kind, text=str(payload.get('text', ''))[-8000:]))
                    stage['evidence'] = evidence[-80:]
                    self.store.put('stage', stage, db)
        if job:
            self._wait(str(job['id']))

    def _publish_compiled(self, run: Record, db: sqlite3.Connection, *, validated: bool) -> None:
        output = self.repo / 'llm' / 'peach' / str(run['protocol'])
        path = output / 'datamodel.xml'
        manifest = output / 'datamodel_dsl' / 'schema_manifest.json'
        if path.is_file() and manifest.is_file():
            models = split_packet_datamodels(path.read_text(encoding='utf-8'),
                cast(dict[str, object], json.loads(manifest.read_text(encoding='utf-8'))))
            publish_datamodels(self.store, run, models, db, validated=validated, replace=True)

    def _publish_family(self, family_id: str) -> None:
        run = self.store.get('run', self.run_id)
        protocol = str(run['protocol'])
        directory = self.repo / 'llm' / 'peach' / protocol / 'datamodel_dsl'
        # Compile before taking the chat transaction so other families can publish
        # and SSE can keep reading while the compiler works.
        try:
            models = compile_family_datamodels(protocol, directory, family_id)
        except (OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired):
            # Assembly repair still gets the original DSL and refreshes previews
            # from the final XML when generation completes.
            logging.exception('Could not compile DataModel preview for family %s', family_id)
            return
        with self.lock, self.store.transaction() as db:
            run = self.store.get('run', self.run_id, db)
            if run['status'] not in {'starting', 'running', 'waiting_input'}:
                raise PipelineStopped()
            publish_datamodels(self.store, run, models, db, validated=False)

    def request_input(self, kind: str, payload: Record) -> JSON:
        self.check_cancelled()
        if kind == 'ask_resume_state':
            return self.store.get('run', self.run_id)['mode'] != 'fresh'
        job = self._job('decision', document(question=kind, arguments=payload))
        with self.store.transaction() as db:
            self.store.put('dispatch', job, db)
        return self._wait(str(job['id']))

    def boundary(self, index: int) -> tuple[int, str]:
        self.check_cancelled()
        with self.store.transaction() as db:
            run = self.store.get('run', self.run_id, db)
            requirements = cast(list[Record], run.get('requirements', []))
            due = [r for r in requirements if not r.get('applied') and int(str(r['step'])) <= index]
            target = min([index] + [int(str(r['step'])) for r in due])
            for item in due:
                if int(str(item['step'])) == target:
                    item['applied'] = True
            texts = [str(item['text']) for item in requirements if int(str(item['step'])) == target]
            run['requirements'] = cast(list[JSON], requirements)
            if target < index:
                if target <= 2:
                    clear_datamodel(self.store, self.session, db)
                run['confirmed_steps'] = [v for v in array(run.get('confirmed_steps', [])) if isinstance(v, int) and v < target]
                for collection in ('stage', 'message'):
                    for message in self.store.list(collection, self.session, db):
                        if message.get('run_id') == self.run_id and isinstance(message.get('step'), int) and int(str(message['step'])) >= target:
                            message['superseded'] = True
                            self.store.save(collection, message, db) if collection == 'message' else self.store.put(collection, message, db)
            self.store.save('run', run, db)
        if target == index:
            self._restore_checkpoints(index)
            if index == 6:
                with self.store.transaction() as db:
                    run = self.store.get('run', self.run_id, db)
                    run['execution_finished'] = True
                    self.store.save('run', run, db)
        return target, '\n\n'.join(texts)

    def _restore_checkpoints(self, index: int) -> None:
        """A saved next-step index must never bypass an unconfirmed checkpoint."""
        for checkpoint in sorted(CHECKPOINTS):
            run = self.store.get('run', self.run_id)
            if index <= checkpoint or checkpoint in array(run.get('confirmed_steps', [])):
                continue
            previous = [s for s in self.store.list('stage', self.session)
                        if s.get('run_id') == run.get('source_run') and s.get('step') == checkpoint
                        and s['status'] == 'completed' and not s.get('superseded')]
            stage = document(**(previous[-1] if previous else {}))
            stage.update(id=uid(), session_id=self.session, run_id=self.run_id, step=checkpoint,
                         title=STEP_NAMES[checkpoint], status='completed', created_at=now(),
                         packet_types=run.get('packet_types', []))
            self.stage_id = str(stage['id'])
            job = self._job('summary', {})
            with self.store.transaction() as db:
                self.store.put('stage', stage, db)
                self.store.put('dispatch', job, db)
                run.update(current_step=checkpoint, activity='正在恢复阶段结果…')
                self.store.save('run', run, db)
            self._wait(str(job['id']))
