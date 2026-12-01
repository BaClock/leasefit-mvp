"""Local, offline LoRA experiment. Reviewed labels only; never a production approval."""
import argparse
import gc
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import random
import resource
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from leasefit.semantic.training_data import prepare_export, load_partition, digest, file_hash
from leasefit.semantic.schema import validate, InvalidExtraction
from leasefit.semantic.training_lock import exclusive


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def configuration(path):
    value = json.loads(Path(path).read_text(encoding='utf-8'))
    if value.get('schema') != 'leasefit-lora-config-1' or len(value.get('revision', '')) != 40:
        raise ValueError('A pinned model revision and configuration are required')
    return value


def download(config):
    from urllib.request import urlopen
    target = Path(config['model_directory'])
    target.mkdir(parents=True, exist_ok=True)
    metadata_url = f"https://huggingface.co/api/models/{config['model_id']}/revision/{config['revision']}?blobs=true"
    with urlopen(metadata_url,timeout=60) as response:
        metadata = json.load(response)
    if metadata['sha'] != config['revision']:
        raise ValueError('Model revision did not match official metadata')
    allowed = {'config.json','generation_config.json','tokenizer.json','tokenizer_config.json','merges.txt',
        'vocab.json','model.safetensors','LICENSE','README.md'}
    files = {}
    for entry in metadata['siblings']:
        name = entry['rfilename']
        if name not in allowed:
            continue
        path = target / name
        def valid_file():
            if not path.exists() or path.stat().st_size != entry['size']:
                return False
            if entry.get('lfs'):
                return file_hash(path) == entry['lfs']['sha256']
            payload = path.read_bytes()
            return hashlib.sha1(f'blob {len(payload)}\0'.encode() + payload).hexdigest() == entry['blobId']
        if not valid_file():
            url = f"https://huggingface.co/{config['model_id']}/resolve/{config['revision']}/{name}?download=true"
            temporary = path.with_suffix(path.suffix + '.part')
            print(json.dumps({'downloading':name,'bytes':entry['size']}),flush=True)
            with urlopen(url,timeout=120) as response, temporary.open('wb') as handle:
                for chunk in iter(lambda:response.read(1024*1024),b''):
                    handle.write(chunk)
            temporary.replace(path)
            if not valid_file():
                raise ValueError('Official file checksum mismatch: ' + name)
        files[name] = file_hash(path)
    if not allowed <= files.keys():
        raise ValueError('Incomplete model snapshot')
    write_json(target / 'leasefit-download.json', {'model': config['model_id'], 'revision': config['revision'],
        'license': config['license'], 'files': files})
    print(json.dumps({'downloaded': str(target), 'files': len(files)}), flush=True)


def verify_weights(config):
    root = Path(config['model_directory'])
    manifest = json.loads((root / 'leasefit-download.json').read_text(encoding='utf-8'))
    if manifest['model'] != config['model_id'] or manifest['revision'] != config['revision']:
        raise ValueError('Wrong base model revision')
    for name, expected in manifest['files'].items():
        if file_hash(root / name) != expected:
            raise ValueError('Base model file changed: ' + name)
    return manifest


def encoded(tokenizer, row, limit):
    messages = row['messages']
    prefix = tokenizer.apply_chat_template(messages[:2], tokenize=True, add_generation_prompt=True, enable_thinking=False)
    response = tokenizer(messages[2]['content'] + tokenizer.eos_token, add_special_tokens=False)['input_ids']
    if not prefix or not response or len(prefix) + len(response) > limit:
        raise ValueError('Whole description/answer exceeds context; truncation is forbidden')
    return {'ids': prefix + response, 'prefix': len(prefix), 'response': response}


def adapter_hash(model):
    from peft import get_peft_model_state_dict
    result = hashlib.sha256()
    for name, tensor in sorted(get_peft_model_state_dict(model).items()):
        result.update(name.encode())
        result.update(tensor.detach().float().cpu().contiguous().numpy().tobytes())
    return result.hexdigest()


def load_model(config, adapter=None, training=False):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from peft import LoraConfig, TaskType, get_peft_model, PeftModel
    if config['device'] == 'cuda' and not torch.cuda.is_available():
        raise ValueError('CUDA unavailable; do not silently change experiment hardware')
    dtype = {'bfloat16': torch.bfloat16, 'float16': torch.float16, 'float32': torch.float32}[config['dtype']]
    tokenizer = AutoTokenizer.from_pretrained(config['model_directory'], local_files_only=True, trust_remote_code=False)
    model = AutoModelForCausalLM.from_pretrained(config['model_directory'], local_files_only=True,
        trust_remote_code=False, torch_dtype=dtype, attn_implementation='sdpa').to(config['device'])
    if adapter:
        model = PeftModel.from_pretrained(model, str(adapter), is_trainable=training)
    elif training:
        model = get_peft_model(model, LoraConfig(task_type=TaskType.CAUSAL_LM, r=config['lora_r'],
            lora_alpha=config['lora_alpha'], lora_dropout=0, target_modules=config['target_modules'], bias='none'))
    if training:
        if any(p.requires_grad and 'lora_' not in name for name, p in model.named_parameters()):
            raise ValueError('Base weights must remain frozen')
        if config['gradient_checkpointing']:
            model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant': False})
        model.enable_input_require_grads()
        model.config.use_cache = False
    return model, tokenizer


def response_loss(model, row, device):
    import torch
    import torch.nn.functional as F
    inputs = torch.tensor([row['ids']], dtype=torch.long, device=device)
    # Predict only assistant tokens. Avoid a full [prompt x 152k vocabulary] logits allocation.
    positions = torch.arange(row['prefix'] - 1, len(row['ids']) - 1, device=device)
    logits = model(input_ids=inputs, attention_mask=torch.ones_like(inputs), use_cache=False,
        logits_to_keep=positions).logits
    targets = torch.tensor(row['response'], dtype=torch.long, device=device)
    return F.cross_entropy(logits[0].float(), targets)


def train(config, dataset, output, steps=None, resume=False):
    with exclusive(Path(output) / '.run.lock'), exclusive('/runs/.gpu.lock'):
        return train_locked(config,dataset,output,steps,resume)


def train_locked(config, dataset, output, steps=None, resume=False):
    import torch
    from peft import get_peft_model_state_dict, set_peft_model_state_dict
    started = time.monotonic()
    torch.set_num_threads(config['threads'])
    random.seed(config['seed'])
    torch.manual_seed(config['seed'])
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(config['seed'])
        torch.cuda.reset_peak_memory_stats()
    rows, manifest = load_partition(dataset)
    if not rows:
        raise ValueError('No reviewed training records')
    if config['mode'] != 'smoke' and (len(rows) < 20 or not manifest['counts']['validation']):
        raise ValueError('A non-smoke pilot needs >=20 reviewed train records and group-disjoint validation')
    weight_manifest = verify_weights(config)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    checkpoint = output / 'checkpoint.pt'
    code_hashes = {name: file_hash(Path(__file__).resolve().parents[1] / name) for name in
        ['scripts/semantic_train.py','leasefit/semantic/training_data.py','leasefit/semantic/training_lock.py',
            'leasefit/semantic/schema.py','training/requirements.lock']}
    identity = digest({'config': config, 'dataset_hash': manifest['dataset_hash'], 'code':code_hashes})
    if checkpoint.exists() and not resume:
        raise ValueError('Existing run; use --resume or a new output directory')
    if resume and not checkpoint.exists():
        raise ValueError('No checkpoint to resume')
    prior = json.loads((output / 'run.json').read_text()) if resume else None
    if prior and prior['identity'] != identity:
        raise ValueError('Dataset/model/config changed; resuming would mix experiments')
    model, tokenizer = load_model(config, training=True)
    tensors = [encoded(tokenizer, row, config['max_sequence_tokens']) for row in rows]
    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=config['learning_rate'])
    first_step, losses = 0, []
    if resume:
        # This is our own local checkpoint; do not accept downloaded pickle checkpoints.
        state = torch.load(checkpoint, map_location='cpu', weights_only=False)
        if state['identity'] != identity:
            raise ValueError('Checkpoint identity mismatch')
        set_peft_model_state_dict(model, state['adapter'])
        optimizer.load_state_dict(state['optimizer'])
        torch.set_rng_state(state['rng'])
        if torch.cuda.is_available():
            torch.cuda.set_rng_state_all(state['cuda_rng'])
        first_step, losses = state['step'], state['losses']
    before = adapter_hash(model)
    model.eval()
    with torch.no_grad():
        initial_loss = sum(float(response_loss(model, row, config['device'])) for row in tensors) / len(tensors)
    report = {'schema': 'semantic-lora-run-1', 'identity': identity, 'config': config,
        'dataset_hash': manifest['dataset_hash'], 'counts': manifest['counts'], 'prompt': manifest['prompt'],
        'code_hashes':code_hashes,
        'model_files': weight_manifest['files'], 'steps': first_step, 'losses': losses,
        'adapter_hash_before_this_invocation': before, 'initial_train_loss_this_invocation': initial_loss,
        'baseline_train_loss':prior['baseline_train_loss'] if prior else initial_loss,
        'initial_adapter_hash':prior['initial_adapter_hash'] if prior else before,
        'invocation_history':(prior.get('invocation_history',[]) if prior else []) +
            [{'start_step':first_step,'resumed':resume,'initial_train_loss':initial_loss,'adapter_hash_before':before}],
        'resumed': resume, 'independent_quality_measured': False, 'production_eligible': False,
        'gpu':torch.cuda.get_device_name() if torch.cuda.is_available() else None,
        'packages': {name: importlib.metadata.version(name) for name in ['torch', 'transformers', 'peft', 'accelerate', 'safetensors']}}
    write_json(output / 'run.json', report)
    model.train()
    max_steps = steps if steps is not None else config['max_steps']
    if max_steps <= first_step:
        raise ValueError('Requested total steps must exceed saved step')
    for step in range(first_step, max_steps):
        optimizer.zero_grad(set_to_none=True)
        loss = response_loss(model, tensors[step % len(tensors)], config['device'])
        if not math.isfinite(float(loss.detach())):
            raise ValueError('Non-finite training loss')
        loss.backward()
        norm = torch.nn.utils.clip_grad_norm_([p for p in model.parameters() if p.requires_grad], 1.0)
        if not math.isfinite(float(norm)) or float(norm) <= 0:
            raise ValueError('Missing or non-finite gradients')
        optimizer.step()
        losses.append({'step': step + 1, 'loss': float(loss.detach()), 'gradient_norm': float(norm)})
        pending_checkpoint = output / 'checkpoint.pt.tmp'
        torch.save({'identity': identity, 'step': step + 1, 'losses': losses, 'optimizer': optimizer.state_dict(),
            'adapter': {key: value.detach().cpu() for key, value in get_peft_model_state_dict(model).items()},
            'rng': torch.get_rng_state(), 'cuda_rng': torch.cuda.get_rng_state_all() if torch.cuda.is_available() else []}, pending_checkpoint)
        pending_checkpoint.replace(checkpoint)
        model.save_pretrained(output / 'adapter', safe_serialization=True)
        report.update(steps=step + 1, losses=losses, adapter_hash=adapter_hash(model))
        write_json(output / 'run.json', report)
        print(json.dumps(losses[-1]), flush=True)
    if before == adapter_hash(model):
        raise ValueError('Optimizer did not change adapter parameters')
    model.eval()
    with torch.no_grad():
        final_loss = sum(float(response_loss(model, row, config['device'])) for row in tensors) / len(tensors)
    expected_hash = adapter_hash(model)
    report.update(final_train_loss=final_loss, trainable_parameters=sum(p.numel() for p in model.parameters() if p.requires_grad),
        peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        peak_cuda_allocated_bytes=torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None)
    del optimizer, loss, model
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    reloaded, _ = load_model(config, output / 'adapter')
    reloaded.eval()
    with torch.no_grad():
        reload_loss = sum(float(response_loss(reloaded, row, config['device'])) for row in tensors) / len(tensors)
    report.update(adapter_reload_hash_matches=adapter_hash(reloaded) == expected_hash,
        reloaded_train_loss=reload_loss, reload_loss_matches=abs(reload_loss - final_loss) < 1e-4,
        elapsed_seconds=time.monotonic() - started, status='complete')
    report['total_elapsed_seconds'] = (prior.get('total_elapsed_seconds',0) if prior else 0) + report['elapsed_seconds']
    report['invocation_history'][-1].update(end_step=max_steps,final_train_loss=final_loss,
        adapter_hash=expected_hash,elapsed_seconds=report['elapsed_seconds'])
    if not report['adapter_reload_hash_matches'] or not report['reload_loss_matches']:
        report['status'] = 'reload-failed'
    write_json(output / 'run.json', report)
    print(json.dumps({key: report[key] for key in ['status', 'steps', 'final_train_loss',
        'adapter_reload_hash_matches', 'reload_loss_matches', 'elapsed_seconds']}), flush=True)
    if report['status'] != 'complete':
        raise ValueError('Saved adapter did not reproduce the trained model')


def evaluate(config, dataset, output, adapter=None, split='validation', max_new_tokens=1536):
    with exclusive('/runs/.gpu.lock'):
        return evaluate_locked(config,dataset,output,adapter,split,max_new_tokens)


def evaluate_locked(config, dataset, output, adapter=None, split='validation', max_new_tokens=1536):
    import torch
    rows, manifest = load_partition(dataset, split)
    if not rows:
        raise ValueError('No reviewed validation examples; independent quality cannot be measured')
    verify_weights(config)
    torch.set_num_threads(config['threads'])
    model, tokenizer = load_model(config, adapter)
    model.eval()
    results = []
    for index, row in enumerate(rows):
        started = time.monotonic()
        prompt = tokenizer.apply_chat_template(row['messages'][:2], tokenize=True,
            add_generation_prompt=True, enable_thinking=False, return_tensors='pt').to(config['device'])
        if prompt.shape[1] + max_new_tokens > config['max_sequence_tokens']:
            raise ValueError('Evaluation input would exceed context; truncation is forbidden')
        with torch.no_grad():
            generated = model.generate(prompt, attention_mask=torch.ones_like(prompt), do_sample=False,
                max_new_tokens=max_new_tokens, pad_token_id=tokenizer.eos_token_id, use_cache=True)
        tail = generated[0, prompt.shape[1]:]
        raw = tokenizer.decode(tail, skip_special_tokens=True)
        gold = validate(row['messages'][2]['content'], row['messages'][1]['content'])
        error, predictions = '', []
        try:
            if len(tail) == max_new_tokens and int(tail[-1]) != tokenizer.eos_token_id:
                raise InvalidExtraction('truncated generation')
            predictions = validate(raw, row['messages'][1]['content'])
        except InvalidExtraction as exc:
            error = str(exc)
        def signature(f):
            return digest({key: f[key] for key in ['code','normalized_value','normalized_unit','scope','state','period','basis','services']})
        remaining = list(gold)
        tp = 0
        for prediction in predictions:
            matched = next((f for f in remaining if signature(f) == signature(prediction)
                and max(f['start'], prediction['start']) < min(f['end'], prediction['end'])), None)
            if matched is not None:
                remaining.remove(matched)
                tp += 1
        results.append({'index': index, 'raw': raw, 'invalid': error, 'tp': tp,
            'fp': len(predictions)-tp, 'fn': len(remaining), 'seconds': time.monotonic()-started})
        print(json.dumps({key: results[-1][key] for key in ['index', 'invalid', 'tp','fp','fn','seconds']}), flush=True)
    counts = {key: sum(row[key] for row in results) for key in ['tp','fp','fn']}
    write_json(output, {'schema':'semantic-lora-diagnostic-1', 'model':config['model_id'],
        'revision':config['revision'], 'adapter':str(adapter) if adapter else None, 'split':split,
        'dataset_hash':manifest['dataset_hash'], 'independent_holdout':False,
        'purpose':'train reconstruction only, not generalization' if split == 'train' else 'development validation, not final holdout',
        'precision':counts['tp']/(counts['tp']+counts['fp']) if counts['tp']+counts['fp'] else None,
        'recall':counts['tp']/(counts['tp']+counts['fn']) if counts['tp']+counts['fn'] else None,
        'invalid_count':sum(bool(row['invalid']) for row in results), 'counts':counts,
        'records':results, 'production_eligible':False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'download', 'train', 'evaluate'])
    parser.add_argument('--config', default='training/qwen06-smoke.json')
    parser.add_argument('--input')
    parser.add_argument('--dataset', default='/runs/dataset')
    parser.add_argument('--output')
    parser.add_argument('--steps', type=int)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--adapter')
    parser.add_argument('--model-directory', help='Download location override, for initial cache preparation only')
    parser.add_argument('--split', choices=['train','validation'], default='validation')
    parser.add_argument('--max-new-tokens', type=int, default=1536)
    args = parser.parse_args()
    if args.action == 'prepare':
        print(json.dumps(prepare_export(args.input, args.dataset)), flush=True)
    else:
        config = configuration(args.config)
        if args.model_directory:
            if args.action != 'download':
                parser.error('--model-directory is only allowed when downloading')
            config['model_directory'] = args.model_directory
        if args.action == 'download':
            download(config)
        elif args.action == 'train':
            train(config, args.dataset, args.output, args.steps, args.resume)
        else:
            evaluate(config, args.dataset, args.output, args.adapter, args.split, args.max_new_tokens)


if __name__ == '__main__':
    main()
