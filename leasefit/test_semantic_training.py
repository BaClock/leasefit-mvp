import json
from pathlib import Path
from tempfile import TemporaryDirectory
from django.test import SimpleTestCase, TestCase
from django.core.management import call_command
from .models import SemanticSample
from .semantic.model_client import example
from .semantic.training_data import digest, prepare_export, load_partition, read_export


class TrainingDataTests(SimpleTestCase):
    def test_running_experiment_is_exclusive_and_lock_recovers_after_exception(self):
        from .semantic.training_lock import exclusive
        with TemporaryDirectory() as root:
            lock=Path(root)/'run.lock'
            with self.assertRaises(RuntimeError):
                with exclusive(lock):
                    with self.assertRaises(ValueError):
                        with exclusive(lock):
                            self.fail('Duplicate experiment acquired the same lock')
                    raise RuntimeError('interrupted')
            with exclusive(lock):
                pass

    def export(self, directory, groups=('g1', 'g2')):
        records, samples = [], []
        for i, group in enumerate(groups):
            text = 'Мощность 40 кВт'
            records.append({'messages': [{'role':'system','content':'extract'}, {'role':'user','content':text},
                {'role':'assistant','content':json.dumps({'facts':[example('power_kw',40,'кВт',text)]})}]})
            samples.append({'key':str(i),'group':group,'label_version':1})
        path = Path(directory) / 'reviewed.jsonl'
        path.write_text(''.join(json.dumps(r)+'\n' for r in records))
        manifest = {'schema':'semantic-sft-train-1','split':'train','prompt':'facts-prompt-10',
            'count':len(records),'samples':samples,'dataset_hash':digest(records),
            'holdout_included':False,'source_supplements_included':False}
        path.with_suffix('.jsonl.manifest.json').write_text(json.dumps(manifest))
        return path, manifest

    def test_two_examples_have_no_fake_validation_and_roundtrip_integrity(self):
        with TemporaryDirectory() as root:
            source, _ = self.export(root)
            first = prepare_export(source, Path(root)/'a')
            second = prepare_export(source, Path(root)/'b')
            self.assertEqual(first, second)
            self.assertEqual(first['counts'], {'train':2,'validation':0})
            self.assertEqual(len(load_partition(Path(root)/'a')[0]),2)

    def test_object_duplicates_share_a_split_and_never_leak_to_validation(self):
        with TemporaryDirectory() as root:
            source, _ = self.export(root, ('g1','g1','g2','g3','g4','g5','g6'))
            result = prepare_export(source, Path(root)/'split')
            groups = [{r['group'] for r in result['membership'][key]} for key in ('train','validation')]
            self.assertFalse(groups[0] & groups[1])
            self.assertGreater(result['counts']['validation'],0)
            self.assertEqual(len(load_partition(Path(root)/'split','validation')[0]),result['counts']['validation'])

    def test_drafts_holdout_unreviewed_and_changed_sources_are_rejected(self):
        with TemporaryDirectory() as root:
            source, manifest = self.export(root)
            for change in ({'holdout_included':True},{'source_supplements_included':True},{'split':'holdout'},
                {'dataset_hash':'changed'}, {'samples':[{'key':'0','group':'g1','label_version':0}]*2}):
                source.with_suffix('.jsonl.manifest.json').write_text(json.dumps({**manifest,**change}))
                with self.assertRaises(ValueError):
                    read_export(source)

    def test_postsplit_file_tampering_is_rejected(self):
        with TemporaryDirectory() as root:
            source, _ = self.export(root)
            destination=Path(root)/'split'
            prepare_export(source,destination)
            (destination/'train.jsonl').write_text('{}\n')
            with self.assertRaises(ValueError):
                load_partition(destination)


class ReviewBatchTests(TestCase):
    def test_batch_is_complete_train_only_and_never_marks_drafts_reviewed(self):
        text='Мощность 40 кВт. ' + 'Описание помещения. '*18
        SemanticSample.objects.create(key='a'*64,group='g'*64,split='train',text=text)
        SemanticSample.objects.create(key='b'*64,group='h'*64,split='holdout',text=text)
        with TemporaryDirectory() as root:
            target=Path(root)/'batch.json'
            call_command('semantic_review_batch',output=str(target),count=3)
            result=json.loads(target.read_text())
            self.assertEqual(len(result['samples']),1)
            self.assertEqual(result['samples'][0]['text'],text)
            self.assertIs(result['samples'][0]['human_confirmed'],False)
        self.assertFalse(SemanticSample.objects.filter(reviewed_at__isnull=False).exists())
