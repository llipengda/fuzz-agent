"""Compile and extract packet-specific XML without changing pipeline artifacts."""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from typing import TypedDict, cast
import xml.etree.ElementTree as ET

from core.datamodel_dsl import compile_dsl_subprocess, packet_choice_name, render_root_module
from peach_dsl.compiler import PEACH_NAMESPACE, validate_dsl_dependencies


class PacketDataModel(TypedDict):
    packet_type: str
    xml: str


def _mapping(value: object) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise ValueError('Expected a DataModel manifest object')
    return cast(Mapping[str, object], value)


def _items(value: object) -> list[object]:
    if not isinstance(value, list):
        raise ValueError('Expected a DataModel manifest list')
    return cast(list[object], value)


def _groups(manifest: Mapping[str, object]) -> list[Mapping[str, object]]:
    return [_mapping(group) for group in _items(manifest['packet_groups'])]


def split_packet_datamodels(xml: str, manifest: Mapping[str, object]) -> list[PacketDataModel]:
    """Keep each packet and its referenced models, using the actual union refs.

    The manifest's ``model_name`` is not the compiler's emitted model name.
    Following the assembly's union also handles imported aliases and schemas
    whose names were changed by the compiler to resolve a collision.
    """
    root = ET.fromstring(xml)
    namespace = root.tag.removesuffix('Peach')
    models = {child.attrib['name']: child for child in root if child.tag == namespace + 'DataModel'}
    if not models:
        raise ValueError('Compiled XML contains no DataModels')
    # The compiler emits dependencies first, so the assembled array is last.
    array = next(reversed(models.values()))
    packets = array.find(f"{namespace}Block[@name='packets']")
    union = models.get(packets.get('ref', '')) if packets is not None else None
    choices = union.find(f"{namespace}Choice[@name='packet_union']") if union is not None else None
    if choices is None:
        raise ValueError('Compiled XML has no assembled packet union')
    references = {child.get('name'): child.get('ref') for child in choices}

    previews: list[PacketDataModel] = []
    used_choices: set[str] = set()
    for group in _groups(manifest):
        for raw_model in _items(group['packet_models']):
            packet_type = str(_mapping(raw_model)['packet_type'])
            base_choice = packet_choice_name(packet_type)
            choice = base_choice
            suffix = 2
            while choice in used_choices:
                choice = f'{base_choice}_{suffix}'
                suffix += 1
            used_choices.add(choice)
            name = references.get(choice)
            if name is None or name not in models:
                raise ValueError(f'Compiled XML is missing packet type {packet_type}')

            required: set[str] = set()
            pending = [name]
            while pending:
                current = pending.pop()
                if current in required:
                    continue
                required.add(current)
                for node in models[current].iter():
                    reference = node.get('ref', '').split('.', 1)[0]
                    if reference in models and reference not in required:
                        pending.append(reference)

            preview = ET.Element(root.tag, root.attrib)
            for child in root:
                if child.tag != namespace + 'DataModel' or child.get('name') in required:
                    preview.append(deepcopy(child))
            ET.register_namespace('', PEACH_NAMESPACE)
            ET.register_namespace('xsi', 'http://www.w3.org/2001/XMLSchema-instance')
            ET.indent(preview, space='  ')
            previews.append({
                'packet_type': packet_type,
                'xml': ET.tostring(preview, encoding='utf-8', xml_declaration=True).decode('utf-8'),
            })
    return previews


def compile_family_datamodels(protocol: str, dsl_dir: Path, family_id: str) -> list[PacketDataModel]:
    """Compile a finished family once in an isolated copy of its dependencies."""
    dsl_dir = dsl_dir.resolve()
    manifest = _mapping(json.loads((dsl_dir / 'schema_manifest.json').read_text(encoding='utf-8')))
    group = next((group for group in _groups(manifest) if group['id'] == family_id), None)
    if group is None:
        raise ValueError(f'Unknown DataModel family {family_id}')
    family_manifest = {**manifest, 'packet_groups': [group]}
    dependencies = validate_dsl_dependencies(dsl_dir / f'family_{family_id}.py')
    shared = dsl_dir / 'shared_model.py'
    if shared not in dependencies:
        dependencies.update(validate_dsl_dependencies(shared))
    with tempfile.TemporaryDirectory(prefix='peach-family-preview-') as directory:
        copied = Path(directory)
        for source in dependencies:
            destination = copied / source.relative_to(dsl_dir)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes())
        entry = copied / 'root.py'
        entry.write_text(render_root_module(protocol, family_manifest), encoding='utf-8')
        output = copied / 'datamodel.xml'
        result = compile_dsl_subprocess(entry, output)
        if result.returncode != 0:
            raise ValueError((result.stdout + result.stderr).strip())
        return split_packet_datamodels(output.read_text(encoding='utf-8'), family_manifest)
