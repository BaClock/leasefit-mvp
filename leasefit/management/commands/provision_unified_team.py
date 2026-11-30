import json, os, secrets
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from django.contrib.auth.models import User
from django.db import transaction
from django.forms.models import model_to_dict
from leasefit.models import Membership, MigrationRecord, AuditEvent

class Command(BaseCommand):
    help='Explicitly retain Maria as sole active manager and provision two realtors; preserve historical users.'
    def add_arguments(self,p):
        p.add_argument('--manager-user',type=int,required=True)
        p.add_argument('--agency',type=int,required=True)
        p.add_argument('--credentials-file',required=True)
    @transaction.atomic
    def handle(self,**o):
        manager=User.objects.get(pk=o['manager_user'])
        member=Membership.objects.select_for_update().get(user=manager,agency_id=o['agency'],role='manager')
        identity='unified-operators-2026-11-30'
        passwords=[];operators=[]
        for n in (1,2):
            known=MigrationRecord.objects.filter(source_system=identity,source_model='auth.user',source_id=n).first()
            if known:
                user=User.objects.get(pk=known.target_id)
                if not Membership.objects.filter(user=user,agency_id=o['agency'],role='realtor').exists():
                    raise CommandError('Existing operator belongs to another agency or role; explicit review required')
            else:
                name=f'realtor{n}'
                if User.objects.filter(username=name).exists():raise CommandError('Username exists without explicit operator map: '+name)
                password=secrets.token_urlsafe(20)
                user=User.objects.create_user(username=name,password=password,first_name=f'Риелтор {n}')
                Membership.objects.create(user=user,agency_id=o['agency'],role='realtor',active=True)
                MigrationRecord.objects.create(source_system=identity,source_model='auth.user',source_id=n,target_model='auth.user',target_id=user.pk,disposition='operator_created',payload={'username':name,'role':'realtor'})
                passwords.append({'username':name,'password':password})
            operators.append(user.pk)
        active=[manager.pk,*operators]
        original=[{'user':m.user_id,'active':m.active,'role':m.role} for m in Membership.objects.filter(agency_id=o['agency'])]
        Membership.objects.filter(agency_id=o['agency']).exclude(user_id__in=active).update(active=False)
        User.objects.filter(membership__agency_id=o['agency']).exclude(pk__in=active).update(is_active=False)
        User.objects.filter(pk__in=active).update(is_active=True)
        manager.first_name='Мария';manager.save(update_fields=['first_name'])
        member.active=True;member.save(update_fields=['active'])
        if passwords:
            path=Path(o['credentials_file'])
            with path.open('x',encoding='utf8') as f:
                json.dump({'manager':{'name':'Мария','username':manager.username,'password':'Существующий пароль сохранён'},'realtors':passwords},f,ensure_ascii=False,indent=2)
            os.chmod(path,0o600)
            AuditEvent.objects.create(actor=manager,agency_id=o['agency'],action='users.consolidated',resource=identity)
        self.stdout.write('One active manager (Maria), two active realtors; historical users retained. Passwords only in local credentials file.')
