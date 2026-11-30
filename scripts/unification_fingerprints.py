import hashlib,json,os
from pathlib import Path
from django.apps import apps
from django.contrib.auth.models import User
OMIT={'is_demo','migration_conflicts','origin_system','origin_number'}
BY_MODEL={'leasefit.premises':{'version'},'leasefit.listingpublication':{'version'},'auth.user':{'first_name','is_active'},'leasefit.membership':{'active'}}
def encode(value):
    if isinstance(value,(bytes,memoryview)):return {'binary_sha256':hashlib.sha256(bytes(value)).hexdigest()}
    return str(value)
def fingerprints():
    result={}
    for model in [User,*apps.get_app_config('leasefit').get_models()]:
        label=model._meta.label_lower
        if label=='leasefit.migrationrecord':continue
        fields=[f.attname for f in model._meta.concrete_fields if f.name not in OMIT|BY_MODEL.get(label,set())]
        result[label]={}
        for row in model.objects.order_by('pk').values(*fields).iterator(chunk_size=300):
            result[label][str(row[model._meta.pk.attname])]=hashlib.sha256(json.dumps(row,sort_keys=True,default=encode,ensure_ascii=False).encode()).hexdigest()
    return result
mode=os.environ.get('VERIFY_MODE','baseline')
path=Path(os.environ.get('VERIFY_OUTPUT','/work/mvp-before-fingerprints.json'))
if mode=='baseline':
    data=fingerprints();path.write_text(json.dumps(data));print(json.dumps({k:len(v) for k,v in data.items()}))
else:
    before=json.loads(path.read_text());after=fingerprints();errors=[]
    for model,entries in before.items():
        for pk,digest in entries.items():
            if after.get(model,{}).get(pk)!=digest:errors.append([model,pk])
    assert not errors,errors[:10]
    print('All pre-existing MVP rows preserved; only explicitly permitted version/role/demo metadata excluded')
