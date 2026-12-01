"""Prepare whole unreviewed train descriptions. No inferred fact becomes gold."""
import json
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from django.core.management.base import BaseCommand, CommandError
from django.db.models.functions import Length
from leasefit.models import SemanticSample
from leasefit.semantic.forms import readable_facts
from leasefit.semantic.training_data import digest


class Command(BaseCommand):
    help = 'Prepare a small frozen batch for human review, without changing samples or labels'

    def add_arguments(self, parser):
        parser.add_argument('--output', required=True)
        parser.add_argument('--count', type=int, default=3)

    def handle(self, **options):
        if not 1 <= options['count'] <= 5:
            raise CommandError('Choose between 1 and 5 complete descriptions')
        target = Path(options['output'])
        if target.exists():
            raise CommandError('Batch already exists; preserve it or choose a new batch name')
        rows = SemanticSample.objects.filter(split='train', reviewed_at__isnull=True).annotate(
            text_length=Length('text')).filter(text_length__gte=250, text_length__lte=1000).order_by('key')[:options['count']]
        samples = []
        for row in rows:
            draft = row.draft.get('facts', {}) if isinstance(row.draft, dict) else row.draft
            samples.append({'key': row.key, 'group': row.group, 'label_version': row.label_version,
                'split': row.split, 'text': row.text,
                'urls': [urlunsplit((u.scheme,u.netloc,u.path,'','')) for r in row.references
                    if r.get('url') and 'source_id' in r for u in [urlsplit(r['url'])]],
                'draft_suggestions': readable_facts(draft), 'human_confirmed': False})
        if not samples:
            raise CommandError('No unreviewed train descriptions of suitable length')
        payload = {'schema': 'semantic-review-batch-1', 'status': 'awaiting-human-review', 'samples': samples}
        payload['batch_hash'] = digest(payload)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        lines = ['# Объявления для ручной проверки', '',
            'Это черновик. Прочитайте полные описания, исправьте и дополните факты. Записи пока не подтверждены.', '']
        for i, sample in enumerate(samples, 1):
            lines.extend([f'## {i}. Объявление', '', *sample['urls'], '', sample['text'], '', '**Черновые подсказки — проверить:**', ''])
            for fact in sample['draft_suggestions']:
                lines.append(f"- {fact['label']}: {fact['value']} {fact['unit']}. Цитата: «{fact['quote']}»")
            lines.extend(['', 'Ответ: верно / исправления / требуется уточнение. Подтверждение относится к целому описанию.', ''])
        target.with_suffix('.md').write_text('\n'.join(lines), encoding='utf-8')
        self.stdout.write(json.dumps({'count': len(samples), 'path': str(target), 'batch_hash': payload['batch_hash'], 'gold_changed': False}))
