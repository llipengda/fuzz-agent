"""Session ownership-independent application services and worker supervision."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import sqlite3
import threading
import time
import zipfile
from typing import cast

from core.chat_endpoint import ChatEndpoint
from core.interaction import JSON
from core.run_lock import ROOT, RunLock
from chat_backend.datamodel import clear_datamodel, latest_datamodels
from chat_backend.model_profiles import ModelProfiles
from chat_backend.models import ACTIVE, InputResponse, StartRun, StepRequirement, UserMessage
from chat_backend.questions import validate_answer
from chat_backend.store import document, objects, json_value, Record, Store, now, strings, uid
from chat_backend.workflow import CHECKPOINTS


class Conflict(ValueError):
    pass


class Sessions:
    def __init__(self, store: Store, repo: Path = ROOT, worker_module: str = 'chat_backend.worker') -> None:
        self.store, self.repo, self.worker_module = store, repo.resolve(), worker_module
        self.models = ModelProfiles(store.root)
        self.run_endpoints: dict[str, ChatEndpoint] = {}
        self.processes: dict[str, subprocess.Popen[bytes]] = {}
        self.threads: list[threading.Thread] = []
        self.mutex = threading.RLock()
        self.closed = False

    def recover(self) -> None:
        with self.store.transaction() as db:
            for run in self.store.list('run', db=db):
                if run['status'] in ACTIVE:
                    run['status'] = 'interrupted'
                    self.store.save('run', run, db)
            for request in self.store.list('request', db=db):
                if request['status'] == 'pending':
                    request['status'] = 'expired'
                    self.store.save('request', request, db)
            for message in self.store.list('message', db=db):
                if message.get('status') == 'running':
                    message['status'] = 'interrupted'
                    self.store.save('message', message, db)
                if message.get('agent_status') in {'queued', 'processing'}:
                    message['agent_status'] = 'interrupted'
                    self.store.save('message', message, db)
            for job in self.store.list('dispatch', db=db):
                if job['status'] in {'queued', 'processing', 'waiting_input'}:
                    job['status'] = 'interrupted'
                    self.store.put('dispatch', job, db)

        for run in self.store.list('run'):
            if run['status'] != 'interrupted' or run.get('archived'):
                continue
            marker = self.repo / 'logs' / str(run['protocol']) / 'chat_run_id'
            if not marker.is_file() or marker.read_text().strip() != run['id']:
                continue
            for _ in range(15):
                try:
                    lock = RunLock(self.repo)
                except RuntimeError:
                    time.sleep(.1)
                    continue
                try:
                    if marker.read_text().strip() == run['id']:
                        self._archive(str(run['id']), -1, interrupted=True)
                finally:
                    lock.close()
                break

    def open(self, session: str) -> None:
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', session):
            raise ValueError('Invalid session ID')
        with self.store.transaction() as db:
            try:
                self.store.get('session', session, db)
            except KeyError:
                self.store.put('session', document(id=session, session_id=session, language='zh-CN', created_at=now()), db)

    def snapshot(self, session: str) -> Record:
        with self.store.transaction() as db:
            record = self.store.get('session', session, db)
            cursor = db.execute('SELECT COALESCE(MAX(id),0) FROM events WHERE session_id=?', (session,)).fetchone()[0]
            return {**record, 'event_cursor': cursor,
                    'attachments': cast(list[JSON], self.store.list('attachment', session, db)),
                    'runs': cast(list[JSON], self.store.list('run', session, db)),
                    'requests': cast(list[JSON], [r for r in self.store.list('request', session, db) if r['status'] == 'pending'])}

    def submit_message(self, session: str, message: UserMessage) -> Record:
        if not message.text.strip():
            raise ValueError('Message text is required')
        name = message.name.strip()
        self.models.endpoint(name)
        return self.store.message(session, 'user', message.text, agent_status='queued', name=name)

    def datamodels(self, session: str) -> list[Record]:
        with self.store.connect() as db:
            return latest_datamodels(self.store, session, db)

    def active(self, session: str, db: sqlite3.Connection | None = None) -> Record:
        runs = [r for r in self.store.list('run', session, db) if r['status'] in ACTIVE]
        if not runs:
            raise Conflict('No active run')
        return runs[-1]

    def respond(self, session: str, answer: InputResponse, *, record_user_reply: bool = True) -> Record:
        with self.store.transaction() as db:
            request = self.store.get('request', answer.request_id, db)
            if request['session_id'] != session:
                raise KeyError('request not found')
            if request['status'] == 'answered' and type(request.get('value')) is type(answer.value) and request.get('value') == answer.value and request.get('text') == answer.text:
                return request
            run = self.store.get('run', str(request['run_id']), db)
            if request['status'] != 'pending' or run['status'] != 'waiting_input':
                raise Conflict('This question is no longer pending')
            validate_answer(request, json_value(answer.value), answer.text)
            if request.get('kind') == 'confirm_checkpoint':
                job = self.store.get('dispatch', str(request['dispatch_id']), db)
                if job['status'] != 'waiting_input':
                    raise Conflict('This checkpoint is no longer pending')
                confirmed = list(cast(list[JSON], run.get('confirmed_steps', [])))
                if request['step'] not in confirmed:
                    confirmed.append(request['step'])
                run.update(confirmed_steps=confirmed, status='running', activity='正在继续生成…')
                job.update(status='completed', value='continue')
                self.store.put('dispatch', job, db)
                self.store.save('run', run, db)
            request.update(status='answered', value=json_value(answer.value), text=answer.text, answered_at=now())
            self.store.save('request', request, db)
            if record_user_reply:
                label = next((str(o['label']) for o in objects(request['options']) if o['value'] == answer.value), json.dumps(answer.value, ensure_ascii=False))
                self.store.save('message', document(id=uid(), session_id=session, role='user',
                                               text=answer.text or label,
                                               request_id=answer.request_id, created_at=now()), db)
        return request

    def finish_stage_summary(self, dispatch_id: str, message_id: str) -> None:
        """Only a completed chat summary can publish a checkpoint or advance work."""
        with self.store.transaction() as db:
            job = self.store.get('dispatch', dispatch_id, db)
            run = self.store.get('run', str(job['run_id']), db)
            if job['status'] != 'processing' or run['status'] not in {'starting', 'running'}:
                return
            stage = self.store.get('stage', str(job['stage_id']), db)
            summary = self.store.get('message', message_id, db)
            if summary['status'] != 'completed':
                raise Conflict('Stage summary has not finished')
            step = int(str(stage['step']))
            if stage['status'] == 'completed':
                run['next_step'] = max(int(str(run.get('next_step', 0))), step + 1)
            if stage['status'] == 'completed' and step in CHECKPOINTS:
                request = document(id=uid(), session_id=run['session_id'], run_id=run['id'],
                                   kind='confirm_checkpoint', step=step, dispatch_id=dispatch_id,
                                   message_id=message_id, status='pending', title='确认后继续',
                                   input_type='choice', options=[{'label': '继续', 'value': 'continue'}],
                                   default_value='continue', context={}, created_at=now())
                self.store.save('request', request, db)
                job['status'] = 'waiting_input'
                run['status'] = 'waiting_input'
            else:
                job['status'] = 'completed'
            run['activity'] = ''
            self.store.put('dispatch', job, db)
            self.store.save('run', run, db)

    def requirement(self, session: str, change: StepRequirement) -> Record:
        with self.store.transaction() as db:
            run = self.active(session, db)
            if run['status'] == 'stopping' or run.get('execution_finished'):
                raise Conflict('The run is stopping or finishing; submit a rerun after it exits')
            requirements = cast(list[JSON], run.get('requirements', []))
            item: Record = document(id=uid(), step=change.step, text=change.text, applied=False)
            requirements.append(item)
            run['requirements'] = requirements
            self.store.save('run', run, db)
        return item

    def stop(self, session: str) -> Record:
        with self.store.transaction() as db:
            run = self.active(session, db)
            if run['status'] == 'stopping':
                return run
            run['status'] = 'stopping'
            run['activity'] = '正在停止生成…'
            self.store.save('run', run, db)
            for request in self.store.list('request', session, db):
                if request['run_id'] == run['id'] and request['status'] == 'pending':
                    request['status'] = 'expired'
                    self.store.save('request', request, db)
            for job in self.store.list('dispatch', session, db):
                if job['run_id'] == run['id'] and job['status'] in {'queued', 'processing', 'waiting_input'}:
                    job['status'] = 'interrupted'
                    self.store.put('dispatch', job, db)
            for message in self.store.list('message', session, db):
                if message.get('run_id') == run['id'] and message.get('status') == 'running':
                    message['status'] = 'interrupted'
                    self.store.save('message', message, db)
        return run

    def resume(self, session: str, *, endpoint: ChatEndpoint) -> Record:
        with self.mutex:
            runs = self.store.list('run', session)
            if not runs or runs[-1]['status'] not in {'stopped', 'interrupted', 'failed'}:
                raise Conflict('No stopped or failed run is ready to resume')
            last = runs[-1]
            has_checkpoint = bool(last.get('archived')) and (
                self.store.root / 'runs' / str(last['id']) / 'archive' / 'pipeline_state.json'
            ).is_file()
            if has_checkpoint:
                return self.start(session, StartRun(protocol=str(last['protocol']),
                    attachment_ids=strings(last['attachment_ids']), mode='resume'), endpoint=endpoint)
            if last['status'] != 'failed':
                raise Conflict('No archived checkpoint matches these inputs; start fresh')
            return self.start(session, StartRun(protocol=str(last['protocol']),
                attachment_ids=strings(last['attachment_ids']),
                instructions=str(last.get('instructions', '')), mode='fresh'), endpoint=endpoint)

    def start(self, session: str, spec: StartRun, *, endpoint: ChatEndpoint) -> Record:
        with self.mutex:
            if self.closed:
                raise Conflict('Service is shutting down')
            try:
                lock = RunLock(self.repo)
            except RuntimeError as error:
                raise Conflict(str(error)) from error
            identifier: str | None = None
            run_recorded = False
            try:
                config = self.store.get('session', session)
                attachments = [self.store.get('attachment', a) for a in spec.attachment_ids]
                if len(set(spec.attachment_ids)) != len(spec.attachment_ids):
                    raise ValueError('Duplicate attachments')
                if any(a['session_id'] != session for a in attachments):
                    raise KeyError('attachment not found')
                if not any(a['kind'] == 'spec' for a in attachments) or not any(a['kind'] == 'seed' for a in attachments):
                    raise ValueError('At least one specification and seed attachment are required')
                fingerprint = hashlib.sha256(json.dumps(document(protocol=spec.protocol, language=config['language'],
                    files=sorted((str(a['kind']), str(a['sha256'])) for a in attachments)), sort_keys=True).encode()).hexdigest()
                source_run: Record | None = None
                if spec.mode != 'fresh':
                    prior = [r for r in self.store.list('run', session) if r.get('fingerprint') == fingerprint
                             and r.get('archived') and (self.store.root / 'runs' / str(r['id']) / 'archive' / 'pipeline_state.json').is_file()]
                    if not prior:
                        raise Conflict('No archived checkpoint matches these inputs; start fresh')
                    source_run = prior[-1]
                if spec.mode == 'rerun' and spec.start_step is None:
                    raise ValueError('rerun requires start_step')
                if spec.mode != 'rerun' and spec.start_step is not None:
                    raise ValueError('start_step is only valid with rerun')
                if spec.mode == 'rerun' and source_run:
                    available = int(str(source_run.get('next_step', 0)))
                    if spec.start_step is not None and spec.start_step > available:
                        raise Conflict('Cannot skip missing prerequisite steps')
                identifier = uid()
                directory = self.store.root / 'runs' / identifier
                seeds = directory / 'seeds'
                seeds.mkdir(parents=True)
                for index, attachment in enumerate(item for item in attachments if item['kind'] == 'seed'):
                    shutil.copyfile(Path(str(attachment['path'])), seeds / f'{index:05d}.raw')
                run: Record = document(id=identifier, session_id=session, protocol=spec.protocol, language=config['language'],
                                   status='starting', mode=spec.mode, start_step=spec.start_step, current_step=None,
                                   fingerprint=fingerprint, attachment_ids=spec.attachment_ids,
                                   rfc_paths=[str(a['path']) for a in attachments if a['kind'] == 'spec'],
                                   seed_dir=str(seeds), instructions='\n\n'.join(filter(None, [str(source_run.get('instructions', '')) if source_run else '', spec.instructions])),
                                   requirements=source_run.get('requirements', []) if source_run else [],
                                   source_run=source_run['id'] if source_run else None, created_at=now(), next_step=0,
                                   activity='正在准备生成任务…', confirmed_steps=[], packet_types=[])
                if source_run:
                    cutoff = spec.start_step if spec.mode == 'rerun' else 6
                    run['confirmed_steps'] = [v for v in cast(list[JSON], source_run.get('confirmed_steps', [])) if isinstance(v, int) and v < int(cutoff or 0)]
                    checkpoint = json.loads((self.store.root / 'runs' / str(source_run['id']) / 'archive' / 'pipeline_state.json').read_text())
                    run['packet_types'] = json_value(checkpoint.get('packet_types', []))
                with self.store.transaction() as db:
                    self.store.save('run', run, db)
                    if spec.mode == 'fresh' or (spec.mode == 'rerun' and int(spec.start_step or 0) <= 2):
                        clear_datamodel(self.store, session, db)
                    if source_run and spec.mode == 'rerun':
                        for message in self.store.list('message', session, db):
                            if message.get('step') is not None and message.get('run_id') == source_run['id'] and int(str(message['step'])) >= int(spec.start_step or 0):
                                message['superseded'] = True
                                self.store.save('message', message, db)
                run_recorded = True
                env = {**os.environ, 'PEACH_CHAT_PARENT_PID': str(os.getpid())}
                self.run_endpoints[identifier] = endpoint
                env['PEACH_CHAT_WORKER_ENDPOINT'] = json.dumps({
                    'model': endpoint.model, 'url': endpoint.url, 'api_key': endpoint.api_key.get_secret_value(),
                    'embedding': {
                        'model': endpoint.embedding.model, 'url': endpoint.embedding.url,
                        'api_key': endpoint.embedding.api_key.get_secret_value(),
                    } if endpoint.embedding else None,
                })
                output = (directory / 'worker.log').open('wb')
                try:
                    # Native extension modules cannot be executed with python -m.
                    runner = 'import importlib, sys; importlib.import_module(sys.argv.pop(1)).main()'
                    process = subprocess.Popen([sys.executable, '-c', runner, self.worker_module, str(self.store.root), identifier],
                        cwd=self.repo, stdout=output, stderr=subprocess.STDOUT,
                        pass_fds=(lock.file.fileno(),), start_new_session=True,
                        env=env)
                finally:
                    output.close()
                self.processes[identifier] = process
                thread = threading.Thread(target=self._supervise, args=(identifier, process, lock), daemon=True)
                self.threads.append(thread)
                thread.start()
                return run
            except BaseException:
                lock.close()
                if identifier is not None:
                    self.run_endpoints.pop(identifier, None)
                if identifier is not None and run_recorded:
                    with self.store.transaction() as db:
                        run = self.store.get('run', identifier, db)
                        run['status'] = 'failed'
                        self.store.save('run', run, db)
                raise

    def _supervise(self, identifier: str, process: subprocess.Popen[bytes], lock: RunLock) -> None:
        try:
            code = process.wait()
            # No descendants may continue writing after archival or lock release.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            for _ in range(20):
                try:
                    os.killpg(process.pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(.1)
            else:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            self._archive(identifier, code)
        except Exception as error:
            with self.store.transaction() as db:
                run = self.store.get('run', identifier, db)
                run.update(status='failed', error=f'Archival/supervision failed: {error}', finished_at=now())
                self.store.save('run', run, db)
        finally:
            self.processes.pop(identifier, None)
            self.run_endpoints.pop(identifier, None)
            lock.close()

    def _archive(self, identifier: str, code: int, *, interrupted: bool = False) -> None:
        run = self.store.get('run', identifier)
        protocol = str(run['protocol'])
        archive = self.store.root / 'runs' / identifier / 'archive'
        archive.mkdir(exist_ok=True)
        output = self.repo / 'llm' / 'peach' / protocol
        if output.is_dir():
            self._copy_tree(output, archive / 'output')
        logs = self.repo / 'logs' / protocol
        if logs.is_dir():
            self._copy_tree(logs, archive / 'logs')
            public_log = archive / 'logs' / 'log.jsonl'
            if public_log.is_file():
                safe_lines: list[str] = []
                for line in public_log.read_text(errors='replace').splitlines():
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if 'reasoning' not in str(event.get('event', '')) and (not run.get('log_session_id') or event.get('session_id') == run['log_session_id']):
                        safe_lines.append(line)
                public_log.write_text('\n'.join(safe_lines), encoding='utf-8')
            checkpoint = logs / 'pipeline_state.json'
            if checkpoint.is_file():
                shutil.copyfile(checkpoint, archive / 'pipeline_state.json')
                run['next_step'] = json.loads(checkpoint.read_text()).get('current_step_index', 0)
        worker_log = archive / 'worker.log'
        if (archive.parent / 'worker.log').exists():
            shutil.copyfile(archive.parent / 'worker.log', worker_log)
        with self.store.transaction() as db:
            current = self.store.get('run', identifier, db)
            status = 'interrupted' if interrupted else ('stopped' if current['status'] == 'stopping' else current.get('worker_outcome', 'failed') if code == 0 else 'failed')
            bundle = self._bundle_output(archive, protocol) if status == 'completed' else None
            current.update(status=status, activity='', exit_code=code, finished_at=now(), next_step=run.get('next_step', 0), archived=True)
            for path in sorted(archive.rglob('*')):
                if path.is_file() and not path.is_symlink():
                    item: Record = document(id=uid(), session_id=run['session_id'], run_id=identifier,
                                       name=str(path.relative_to(archive)), path=str(path), size=path.stat().st_size,
                                       status=status, kind='bundle' if path == bundle else 'evidence')
                    if path == bundle:
                        self.store.save('artifact', item, db)
                    else:
                        self.store.put('evidence', item, db)
            for request in self.store.list('request', str(run['session_id']), db):
                if request['run_id'] == identifier and request['status'] == 'pending':
                    request['status'] = 'expired'
                    self.store.save('request', request, db)
            for message in self.store.list('message', str(run['session_id']), db):
                if message.get('run_id') == identifier and message.get('status') == 'running':
                    message['status'] = 'stopped' if status == 'stopped' else 'failed'
                    self.store.save('message', message, db)
            for job in self.store.list('dispatch', str(run['session_id']), db):
                if job['run_id'] == identifier and job['status'] in {'queued', 'processing', 'waiting_input'}:
                    job['status'] = 'interrupted'
                    self.store.put('dispatch', job, db)
            self.store.save('run', current, db)
        notice = {'completed': '生成已完成，产物已准备好，可下载查看。', 'stopped': '生成已停止，已完成的结果已保存。', 'interrupted': '生成已中断，已完成的结果已保存。'}.get(str(status), '本次生成未完成，已保存当前结果。可以补充要求后重新尝试。')
        self.store.message(str(run['session_id']), 'assistant', notice, run_id=identifier)

    @staticmethod
    def _bundle_output(archive: Path, protocol: str) -> Path | None:
        """Export the final combined protocol DLL and derived DataModel only."""
        output = archive / 'output'
        sources = (output / f'{protocol.upper()}.dll', output / 'datamodel.xml')
        if not all(path.is_file() and not path.is_symlink() for path in sources):
            return None
        bundle = output / f'{protocol}.zip'
        temporary = bundle.with_suffix('.zip.tmp')
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as package:
                for path in sources:
                    package.write(path, arcname=path.name)
            os.replace(temporary, bundle)
        finally:
            temporary.unlink(missing_ok=True)
        return bundle

    def latest_bundle(self, session: str) -> Record:
        bundles = self.store.list('artifact', session)
        if not bundles:
            raise KeyError('No completed artifact')
        return bundles[-1]

    @staticmethod
    def _copy_tree(source: Path, destination: Path) -> None:
        # Never follow user/generated symlinks into unrelated workspace files.
        for path in source.rglob('*'):
            if path.is_symlink() or any(p.is_symlink() for p in path.parents if p != source.parent):
                continue
            target = destination / path.relative_to(source)
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)

    def close(self) -> None:
        self.closed = True
        for run in self.store.list('run'):
            if run['status'] in ACTIVE:
                try:
                    self.stop(str(run['session_id']))
                except Conflict:
                    pass
        # Shutdown is explicit termination; normal user stops remain cooperative.
        for process in list(self.processes.values()):
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for process in list(self.processes.values()):
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        for thread in self.threads:
            thread.join(timeout=10)
