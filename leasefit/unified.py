"""One business card. Existing URLs and POST contracts remain supported."""
from copy import copy
import hashlib
import json
import uuid
from django.contrib import messages
from django.core import signing
from django.shortcuts import render, redirect
from .business import FORMATS, TEMPLATE_VERSION, QUESTION_GROUPS, PROCESS_RULES, QUESTIONS
from .business_fit import defaults, settings_for
from .business_forms import BusinessSetupForm
from .business_fit_forms import BusinessFitForm, validate_profile_area
from .forms import RequestForm, GroupedRequirementsForm, CustomRequirementsFormSet
from .models import ClientRequest, Requirement, Characteristic
from .operations import STRUCTURED, GENERAL_ACCESS

GATES = {'visitor_entry':'customer_access','storage_zone':'storage','unloading_methods':'loading','truck_access':'truck'}
ENGINEERING = {'water_supply','sewerage','ventilation','separate_exhaust'}
SALT = 'leasefit.unified-format-v1'


class UnifiedRequirements(GroupedRequirementsForm):
    def __init__(self,*args,request_obj,**kwargs):
        super().__init__(*args,request_obj=request_obj,**kwargs)
        config=settings_for(request_obj)
        existing={r.characteristic.code:r for r in request_obj.requirements.select_related('characteristic')} if request_obj.pk else {}
        suggested=set(FORMATS[request_obj.business_format].defaults) if request_obj.business_format in FORMATS else set()
        active={code for code,r in existing.items() if r.priority!='na'}
        relevant=suggested | active | {'area_sqm'}
        inherited=set()
        for spec in self.specs:
            code=spec['code'];field=self.fields.get(code+'_priority')
            gate=config.get(GATES.get(code,'')) or code in config.get('engineering',[])
            # The empty detail control means no special restriction. Internal
            # any-access sentinels must not appear as a changed value on roundtrip.
            detail=self.fields.get(code+'_structured')
            if detail and code in GENERAL_ACCESS and code in existing and existing[code].structured_value==GENERAL_ACCESS[code]:
                detail.initial=[] if isinstance(GENERAL_ACCESS[code],list) else None
            if field:
                field.choices=[*field.choices,("critical","Критическое"),("info","Информационное")]
            direct=code in existing and (existing[code].origin=="client" or existing[code].origin.startswith(("norm:","process:")))
            if field and gate and not direct and code not in self.ambiguous_codes:
                field.initial='required';relevant.add(code)
                inherited.add(code)
            elif field and not request_obj.pk and code in suggested:
                field.initial='desired'
            level=request_obj.business_answers.get("levels",{}).get(code)
            if field and code in existing and level in ("critical","info"):
                field.initial=level
                relevant.add(code)
        # A legacy area range is edited here, rather than in a second form.
        if 'area_sqm' not in existing and 'area_sqm_priority' in self.fields:
            if config.get('area_min') is not None or config.get('area_max') is not None:
                self.fields['area_sqm_priority'].initial='required'
                self.fields['area_sqm_min'].initial=config.get('area_min')
                self.fields['area_sqm_max'].initial=config.get('area_max')
        self.floor_in_settings=bool(config.get('floor_min') is not None or config.get('floor_max') is not None) and 'floor' not in active
        if self.floor_in_settings:
            for name,field in self.fields.items():
                if name.startswith('floor_'):field.disabled=True
        for group in self.groups:
            entries=group['primary']+group['advanced']
            for entry in entries:
                origin=entry["origin"]
                if entry["code"] in inherited:
                    entry["source_label"]="Обязательная проверка по формату и процессам бизнеса. Приоритет можно изменить."
                elif origin.startswith("process:"):
                    entry["source_label"]="Ответ о процессе · "+QUESTIONS.get(origin[8:],origin[8:])
                elif origin.startswith("norm:"):
                    entry["source_label"]="Обязательная норма · "+origin[5:]
                names={entry['code']+'_'+suffix for suffix in ('priority','min','max','expected','structured','text')}
                entry['fields']=[field for field in entry['fields'] if field.name in names]
            if self.floor_in_settings:entries=[e for e in entries if e['code']!='floor']
            group['primary']=[e for e in entries if e['code'] in relevant]
            group['advanced']=[e for e in entries if e['code'] not in relevant]


    def clean(self):
        data=super().clean()
        self.levels={}
        for spec in self.specs:
            code=spec["code"]
            name=code+"_priority"
            if data.get(name) in ("critical","info"):
                self.levels[code]=data[name]
                data[name]="required" if data[name]=="critical" else "na"
        if self.req.pk:
            for rule in self.req.requirements.filter(origin__startswith="norm:",priority="required").select_related("characteristic"):
                name=rule.characteristic.code+"_priority"
                changed=any(f.startswith(rule.characteristic.code+"_") and f!=name for f in self.changed_data)
                if name in data and (data[name]!="required" or changed):
                    self.add_error(name,"Обязательное нормативное условие нельзя ослабить.")
        return data


def sync_process_rules(req, changed_codes):
    """Materialize explicit process answers, leaving direct user choices intact."""
    rules={r.characteristic.code:r for r in req.requirements.select_related("characteristic")}
    for question in QUESTION_GROUPS.get(req.business_format.split(".")[0], ()):
        if question not in PROCESS_RULES:
            continue
        code,value=PROCESS_RULES[question]
        rule=rules.get(code)
        if code in changed_codes or (rule and
                (rule.origin=="client" or rule.origin.startswith("norm:"))):
            continue
        origin="process:"+question
        if req.business_answers.get(question)!="yes":
            if rule and rule.origin==origin:
                rule.priority="na"
                rule.save(update_fields=["priority"])
            continue
        if rule and rule.priority=="required" and rule.origin!=origin:
            # Any visitor is weaker than the explicitly requested open entry.
            if not (code=="visitor_entry" and value=="open" and rule.structured_value=="any_visitor"):
                continue
        char=rule.characteristic if rule else Characteristic.objects.get(code=code,agency=None)
        if not rule:
            rule=Requirement(request=req,characteristic=char,name=char.label,unit=char.unit)
        rule.operator="eq"
        rule.priority="required"
        rule.origin=origin
        rule.expected=True
        rule.structured_value=value if char.value_type in STRUCTURED else None
        rule.save()


def input_digest(data):
    return hashlib.sha256(json.dumps({k:data.getlist(k) for k in sorted(data) if not k.startswith('fit-') and k not in {'action','csrfmiddlewaretoken','transition'}},sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def business_card(request,pk=None):
    from .views import load_request, tabs_context, check_version, accessible, audit, active_requirements
    from django.db.models import Q
    from .business_transition import preview
    write=request.method=='POST'
    req=load_request(request,pk,write=write,lock=write) if pk else ClientRequest(owner=request.user,agency=request.member.agency)
    old_code=req.business_format
    data=request.POST if write else None
    selected=data.get('process-business_format',old_code) if write else old_code
    configured=copy(req)
    if not pk and selected in FORMATS:configured.business_format=selected
    form=RequestForm(data,instance=req)
    form.fields['business'].required=False
    form.fields['business'].disabled=True
    grouped=UnifiedRequirements(data,request_obj=configured)
    custom_qs=req.requirements.filter(Q(characteristic__agency__isnull=False)|Q(characteristic__code__in=grouped.ambiguous_codes)) if pk else Requirement.objects.none()
    formset=CustomRequirementsFormSet(data,instance=req,prefix='custom',queryset=custom_qs,form_kwargs={'agency':request.member.agency})
    from .preferences import PreferenceForm
    preferences=PreferenceForm(data,req)
    process=BusinessSetupForm(data,request_obj=req,prefix='process')
    hidden_process={'visitor_entry','unloading_methods','operating_schedule','customers','unloading','storage','extraction'}
    for key in hidden_process:
        if key in process.fields:process.fields[key].disabled=True
    process.questions={k:[f for f in fields if f.name not in hidden_process] for k,fields in process.questions.items()}
    changing=bool(pk and selected in FORMATS and selected!=old_code)
    transition_data=None;changes=[];transfers=();token=''
    if changing:
        process.is_valid()
        proposed,changes,transfers,_=preview(req,selected,active_requirements(req),{k:v for k,v in process.answers().items() if k not in {'selection','selection_origins'} | hidden_process}) if not process.errors else preview(req,selected,active_requirements(req))
        configured=proposed
        transfers=list(transfers)+[('requirement:'+str(r.pk),'Перенести прежнее условие формата: '+str(r)) for r in active_requirements(req) if r.priority=='required' and r.origin.startswith((old_code+'@','process:'))]
        token=signing.dumps({'request':req.pk,'version':req.version,'format':selected,'inputs':input_digest(data)},salt=SALT)
        if data.get('transition'):
            try:
                transition_data=signing.loads(data['transition'],salt=SALT,max_age=1800)
                if transition_data!={'request':req.pk,'version':req.version,'format':selected,'inputs':input_digest(data)}:transition_data=None
            except signing.BadSignature:transition_data=None
    fit_bound=write and data.get('fit_present') and (not changing or transition_data)
    fit=BusinessFitForm(data if fit_bound else None,request_obj=configured,requirements=active_requirements(req) if pk else [],prefix='fit',transfer_choices=transfers)
    fit.fields['business_format'].disabled=True;fit.fields['business_format'].required=False
    fit.fields['source'].required=False
    for key in ['area_min','area_max','customer_access','storage','loading','truck','engineering']:
        fit.fields[key].disabled=True
    if not grouped.floor_in_settings:
        for key in ['floor_min','floor_max']:fit.fields[key].disabled=True
    context={**tabs_context(request,req,'profile'),'preferences':preferences,'form':form,'grouped':grouped,'formset':formset,'process':process,'fit':fit,'new':not pk,'unified':True,'format_changes':changes,'transition':token,'changing_format':changing}
    from .business_transition import LABELS
    for row in changes:
        field=fit.fields.get(row['key'])
        row['label']=field.label if field else LABELS.get(row['key'],row['key'])
        if field and hasattr(field,'choices'):
            labels=dict(field.choices)
            row['before']=labels.get(row['before'],row['before'])
            row['after']=labels.get(row['after'],row['after'])
    if 'transfer' in fit.fields:
        changed_by_key={row['key']:row for row in changes}
        fit.fields['transfer'].choices=[(key,'Сохранить прежнее: '+changed_by_key[key[10:]]['label']+' — '+changed_by_key[key[10:]]['before'] if key.startswith('selection:') else label) for key,label in transfers]
    context['fit_types']=[fit[k] for k in ('preferred','conditional','excluded')]
    context['fit_budget']=[fit[k] for k in ('budget_mode','budget_tolerance')]
    context['fit_area']=[fit[k] for k in ('area_low_mode','area_low_tolerance','area_high_mode','area_high_tolerance')]
    context['fit_floor']=[fit[k] for k in ('floor_min','floor_max')] if grouped.floor_in_settings else []
    context['retained_requirements']=[r for r in active_requirements(req) if r.origin=='client' or r.priority=='required' and not r.origin.startswith((old_code+'@','process:'))] if pk else []
    context['format_defaults']={}
    for code,spec in FORMATS.items():
        candidate=copy(req);candidate.business_format=code;candidate.business_answers={}
        config=defaults(candidate)
        priorities={key:'desired' for key in spec.defaults}
        priorities.update({key:'required' for key,gate in GATES.items() if config.get(gate)})
        priorities.update({key:'required' for key in config['engineering']})
        context['format_defaults'][code]=priorities
    if write:
        if pk and not check_version(request,req):
            form.add_error(None,'Карточка изменилась. Обновите страницу перед сохранением.')
            return render(request,'business_card.html',context,status=409)
        if not pk:
            try:key=uuid.UUID(data.get('creation_key',''))
            except (ValueError,TypeError):key=None
            previous=accessible(request).filter(creation_key=key,owner=request.user).first() if key else None
            if previous:return redirect('objects',pk=previous.pk)
        valid=preferences.is_valid() & form.is_valid() & grouped.is_valid() & formset.is_valid() & process.is_valid()
        if fit_bound:valid=fit.is_valid() & valid
        if valid:valid=validate_profile_area(grouped,formset)
        if changing and (not transition_data or data.get('action')!='apply'):
            return render(request,'business_card.html',context)
        if valid:
            changed_codes={s['code'] for s in grouped.specs if any(n.startswith(s['code']+'_') for n in grouped.changed_data)}
            config=settings_for(configured)
            selection=fit.selection() if fit_bound else dict(config)
            for code in changed_codes:
                priority=grouped.cleaned_data.get(code+'_priority')
                if code in GATES:selection[GATES[code]]=priority=='required' and grouped.cleaned_data.get(code+'_expected')!='no'
                if code in ENGINEERING:
                    engineering=set(selection.get('engineering',[]));engineering.discard(code)
                    if priority=='required' and grouped.cleaned_data.get(code+'_expected')!='no':engineering.add(code)
                    selection['engineering']=sorted(engineering)
                if code=='area_sqm':selection['area_min']=selection['area_max']=None
            transfer_values=set(fit.cleaned_data.get('transfer',[])) if fit_bound else set()
            answers={} if changing else dict(req.business_answers)
            levels=dict(req.business_answers.get("levels",{}))
            for key in changed_codes:
                levels.pop(key,None)
            levels.update(grouped.levels)
            if levels:answers["levels"]=levels
            else:answers.pop("levels",None)
            if data.get('preferences_present'):
                answers.pop("preferences",None)
                if preferences.values():
                    answers["preferences"]=preferences.values()
            category=selected.split('.')[0]
            for name in (*QUESTION_GROUPS.get(category,()),'equipment_notes'):
                if name in process.fields and not process.fields[name].disabled:
                    answers.pop(name,None)
                    if process.cleaned_data.get(name):answers[name]=process.cleaned_data[name]
            if changing:
                for key,value in settings_for(req).items():
                    if 'selection:'+key in transfer_values:selection[key]=value
                for key,value in req.business_answers.items():
                    if 'answer:'+key in transfer_values:answers[key]=value
                if set(selection.get('excluded',[])) & (set(selection.get('preferred',[]))|set(selection.get('conditional',[]))):
                    fit.add_error('transfer','Перенос создаёт противоречивые назначения.')
                    return render(request,'business_card.html',context)
            derived=copy(configured)
            derived.business_answers=answers
            derived.business_format=selected
            origins=answers.get("selection_origins",{})
            process_defaults=defaults(derived)
            for key in ("storage","loading","truck","engineering","customer_access"):
                if not pk or origins.get(key)=="auto":
                    if key=="engineering":
                        selection[key]=sorted(set(process_defaults[key])-{k for k in changed_codes if k in ENGINEERING and grouped.cleaned_data.get(k+"_priority")!="required"})
                    elif not any(k in changed_codes and GATES.get(k)==key for k in GATES):
                        selection[key]=process_defaults[key]
            if changing or changed_codes or (fit_bound and fit.has_changed()) or answers!=req.business_answers:
                answers['selection']=selection
                answers['selection_origins']={k:'carried' if 'selection:'+k in transfer_values else 'auto' if v==process_defaults.get(k) else 'user' for k,v in selection.items()}
            effective_changed=form.has_changed() or bool(changed_codes) or formset.has_changed() or answers!=req.business_answers or selected!=old_code
            if pk and not effective_changed:
                messages.info(request,'Изменений нет. Оценки остаются актуальными.')
                return redirect('objects',pk=req.pk)
            req=form.save(commit=False)
            req.business_format=selected;req.business_answers=answers
            if not pk:req.creation_key=form.cleaned_data['creation_key'];req.business=FORMATS[selected].label
            elif effective_changed:req.version+=1
            req.save()
            specs=grouped.specs
            grouped.specs=[s for s in specs if not pk or s['code'] in changed_codes]
            grouped.save(req);grouped.specs=specs
            # A user changing the level alone owns that decision even if it maps
            # to the same legacy required/na value.
            req.requirements.filter(characteristic__code__in=changed_codes).exclude(
                origin__startswith="norm:").exclude(characteristic__code__in=grouped.ambiguous_codes).update(origin="client")
            if not pk:
                req.requirements.exclude(characteristic__code__in=changed_codes).update(origin=f'{selected}@{TEMPLATE_VERSION}')
            formset.instance=req;formset.save()
            if changing:
                for rule in req.requirements.all():
                    if rule.origin!='client' and (rule.priority=='desired' or rule.origin.startswith((old_code+'@','process:'))) and 'requirement:'+str(rule.pk) not in transfer_values:
                        rule.priority='na';rule.save(update_fields=['priority'])
            if not pk or changing:
                from .business import recommendations
                for char in Characteristic.objects.filter(code__in=recommendations(selected,answers),agency__isnull=True):
                    existing=req.requirements.filter(characteristic=char).first()
                    if char.code in changed_codes or existing and (existing.origin=='client' or existing.priority!='na'):continue
                    value=recommendations(selected,answers)[char.code]
                    values=dict(name=char.label,unit=char.unit,operator='eq',priority='desired',
                        structured_value=value if char.value_type in STRUCTURED else None,expected=value if char.value_type=='boolean' else True,origin=f'{selected}@{TEMPLATE_VERSION}')
                    if existing:
                        for key,value in values.items():setattr(existing,key,value)
                        existing.save(update_fields=list(values))
                    else:Requirement.objects.create(request=req,characteristic=char,**values)
            sync_process_rules(req,changed_codes)
            if effective_changed or not pk:audit(request.user,'profile.updated' if pk else 'request.created',req.pk)
            messages.success(request,'Бизнес-карточка сохранена.' if effective_changed else 'Изменений нет. Оценки остаются актуальными.')
            return redirect('objects',pk=req.pk)
    return render(request,'business_card.html',context)
