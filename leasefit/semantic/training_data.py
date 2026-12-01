"""Deterministic group split of human-reviewed exports. No training dependencies."""
import hashlib
import json
from pathlib import Path
from .schema import validate


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def file_hash(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def read_export(path):
    path = Path(path)
    manifest = json.loads(path.with_suffix(path.suffix + '.manifest.json').read_text(encoding='utf-8-sig'))
    records = [json.loads(line) for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if (manifest.get('schema') != 'semantic-sft-train-1' or manifest.get('split') != 'train'
            or manifest.get('holdout_included') is not False or manifest.get('source_supplements_included') is not False
            or len(records) != manifest.get('count') or len(records) != len(manifest.get('samples', []))
            or not records or digest(records) != manifest.get('dataset_hash')):
        raise ValueError('Not an intact reviewed-train export; holdout/supplement data is forbidden')
    keys = set()
    for row, meta in zip(records, manifest['samples']):
        if not meta.get('group') or not meta.get('key') or meta.get('label_version', 0) < 1 or meta['key'] in keys:
            raise ValueError('Missing human annotation version, group or duplicate key')
        keys.add(meta['key'])
        messages = row.get('messages', [])
        if [m.get('role') for m in messages] != ['system', 'user', 'assistant']:
            raise ValueError('Expected full system/user/assistant messages')
        if any(not isinstance(m.get('content'), str) for m in messages) or not messages[1]['content'].strip():
            raise ValueError('Invalid or empty description')
        validate(messages[2]['content'], messages[1]['content'])
    return records, manifest


def prepare_export(source, destination, seed=20261202):
    records, manifest = read_export(source)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    group_ids = sorted({m['group'] for m in manifest['samples']}, key=lambda group: digest([seed, group]))
    # Two initial examples can only verify the optimizer; do not pretend to have validation.
    validation = set(group_ids[:max(1, len(group_ids) // 5)]) if len(group_ids) >= 5 else set()
    partitions = {'train': [], 'validation': []}
    membership = {'train': [], 'validation': []}
    for row, meta in zip(records, manifest['samples']):
        split = 'validation' if meta['group'] in validation else 'train'
        partitions[split].append(row)
        membership[split].append(meta)
    for split, rows in partitions.items():
        (destination / f'{split}.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')
    result = {'schema': 'semantic-training-split-1', 'source_hash': manifest['dataset_hash'],
        'source_file_sha256': file_hash(source), 'source_split': 'reviewed-train-only', 'seed': seed,
        'prompt': manifest['prompt'], 'membership': membership, 'holdout_included': False,
        'counts': {key: len(rows) for key, rows in partitions.items()},
        'files': {key: file_hash(destination / f'{key}.jsonl') for key in partitions}}
    result['dataset_hash'] = digest(result)
    (destination / 'manifest.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def load_partition(directory, split='train'):
    directory = Path(directory)
    manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
    fingerprint = {key: value for key, value in manifest.items() if key != 'dataset_hash'}
    if manifest.get('schema') != 'semantic-training-split-1' or digest(fingerprint) != manifest.get('dataset_hash'):
        raise ValueError('Dataset manifest changed')
    if manifest.get('holdout_included') is not False or manifest.get('source_split') != 'reviewed-train-only':
        raise ValueError('Only reviewed train may be used for training/validation')
    groups = [{row['group'] for row in manifest['membership'][key]} for key in ('train', 'validation')]
    if groups[0] & groups[1]:
        raise ValueError('Train/validation object group leakage')
    for key in ('train', 'validation'):
        if file_hash(directory / f'{key}.jsonl') != manifest['files'][key]:
            raise ValueError('Dataset file changed')
    records = [json.loads(line) for line in (directory / f'{split}.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    if len(records) != manifest['counts'][split] or len(records) != len(manifest['membership'][split]):
        raise ValueError('Dataset count mismatch')
    return records, manifest
