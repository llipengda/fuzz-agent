"""Fresh interpreter entry point; no HTTP imports or shared global config."""
from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import signal
import sys
import threading
import time
from pydantic import TypeAdapter, ValidationError

from core import chat_endpoint
from core.config import build_config_from_args
from core.interaction import PipelineStopped, use_interaction
from core.log import log_session
from core.run_lock import ROOT
from chat_backend.port import WebInteraction
from chat_backend.store import Store, strings, json_value


class ProgressHandler(logging.Handler):
    def __init__(self, port: WebInteraction) -> None:
        super().__init__(logging.INFO)
        self.port = port

    def emit(self, record: logging.LogRecord) -> None:
        # Reasoning content and full third-party payloads never enter chat events.
        event = getattr(record, 'event', '')
        if event in {'verification_result', 'agent_start', 'agent_end', 'task_start', 'task_end', 'task_error'}:
            try:
                self.port.emit(event, {'text': record.getMessage()[-8000:], 'thread': record.threadName})
            except PipelineStopped:
                pass


def main() -> None:
    endpoint_json = os.environ.pop('PEACH_CHAT_WORKER_ENDPOINT', None)
    store, run_id = Store(Path(sys.argv[1])), sys.argv[2]
    run = store.get('run', run_id)
    parent = int(os.environ['PEACH_CHAT_PARENT_PID'])

    def orphan_watch() -> None:
        while True:
            if os.getppid() != parent:
                # Kill the isolated worker process group, including validators.
                os.killpg(os.getpgrp(), signal.SIGKILL)
            time.sleep(1)

    threading.Thread(target=orphan_watch, daemon=True).start()
    port = WebInteraction(store, run_id)
    handler = ProgressHandler(port)
    protocol = str(run['protocol'])
    outcome = 'failed'
    try:
        if endpoint_json is None:
            raise RuntimeError('Missing Web model configuration for this run')
        try:
            endpoint = TypeAdapter(chat_endpoint.ChatEndpoint).validate_json(endpoint_json)
        except ValidationError:
            raise RuntimeError('Invalid Web model configuration for this run') from None
        if endpoint.embedding is None:
            raise RuntimeError('Missing embedding configuration for this run')
        marker = ROOT / 'logs' / protocol / 'chat_run_id'
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(run_id)
        source_id = run.get('source_run')
        if source_id:
            archive = store.root / 'runs' / str(source_id) / 'archive'
            source = archive / 'output'
            target = ROOT / 'llm' / 'peach' / protocol
            if target.exists():
                shutil.rmtree(target)
            if source.exists():
                shutil.copytree(source, target)
            checkpoint = ROOT / 'logs' / protocol / 'pipeline_state.json'
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(archive / 'pipeline_state.json', checkpoint)
        chat_endpoint.worker_chat_endpoint = endpoint
        build_config_from_args(protocol, str(run['seed_dir']), strings(run['rfc_paths']), language=str(run['language']))
        with use_interaction(port), log_session(protocol) as pipeline_log:
            with store.transaction() as db:
                record = store.get('run', run_id, db)
                record['log_session_id'] = pipeline_log.session_id
                store.put('run', record, db)
            logging.getLogger().addHandler(handler)
            try:
                from pipeline.peach import PeachPipeline
                pipeline = PeachPipeline()
                if run['mode'] == 'rerun':
                    pipeline.invalidate_from_step(int(str(run['start_step'])))
                pipeline.run_instructions = str(run['instructions'])
                pipeline()
                outcome = 'completed' if pipeline.state['current_step_index'] >= len(pipeline.steps()) else 'stopped'
                with store.transaction() as db:
                    record = store.get('run', run_id, db)
                    record['token_usage'] = json_value(pipeline.state.get('token_usage_total', {}))
                    store.save('run', record, db)
            finally:
                logging.getLogger().removeHandler(handler)
    except PipelineStopped:
        outcome = 'stopped'
    except Exception as error:
        logging.exception('Web pipeline failed')
        with store.transaction() as db:
            record = store.get('run', run_id, db)
            record['error'] = str(error)
            store.save('run', record, db)
    finally:
        with store.transaction() as db:
            record = store.get('run', run_id, db)
            record['worker_outcome'] = outcome
            store.put('run', record, db)


if __name__ == '__main__':
    main()
