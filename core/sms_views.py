from uuid import uuid4, UUID
from datetime import timedelta
from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_GET
from .decorators import admin_required, manager_required
from .models import SmsSettings, SmsMessage, SmsContact
from .sms import (normalize_phone, validate_template, gsm_text, segments, live_ready, automatic_ready,
                  provider_configured, eligible, balance, render_message)
import re

def t(request,sw,en):
    return en if request.session.get('lang')=='en' else sw

class SettingsForm(forms.ModelForm):
    class Meta:
        model=SmsSettings
        fields=['sender','mode','sale_enabled','credit_enabled','repayment_enabled',
                'sale_template','credit_template','repayment_template','blocked_numbers']
        widgets={**{f:forms.Textarea(attrs={'rows':3,'maxlength':300}) for f in ('sale_template','credit_template','repayment_template')},
                 'blocked_numbers':forms.Textarea(attrs={'rows':3,'placeholder':'0712345678'})}
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        from .templatetags.kijolang import sw_text
        if 'mode' in self.fields:self.fields['mode'].choices=[(k,sw_text(v)) for k,v in SmsSettings.MODES]
        for field in self.fields.values():
            if not isinstance(field.widget,forms.CheckboxInput):field.widget.attrs['class']='form-control'
    def clean_sender(self):
        value=self.cleaned_data['sender'].strip().upper()
        if not re.fullmatch(r'[A-Z0-9 .-]{1,11}',value) or not re.search('[A-Z]',value):
            raise ValidationError('Use a valid approved sender name (1-11 characters).')
        return value
    def clean_mode(self):
        mode=self.cleaned_data['mode']
        if mode=='live' and not live_ready():
            raise ValidationError('Configure the server credentials and live switch first. Demo cannot send live SMS.')
        return mode
    def clean_sale_template(self): return validate_template(self.cleaned_data['sale_template'])
    def clean_credit_template(self): return validate_template(self.cleaned_data['credit_template'])
    def clean_repayment_template(self): return validate_template(self.cleaned_data['repayment_template'])
    def clean_blocked_numbers(self):
        raw=self.cleaned_data['blocked_numbers']
        result=[]
        for line in raw.splitlines():
            if not line.strip():continue
            n=normalize_phone(line)
            if not n:raise ValidationError('Enter one valid mobile number on each line.')
            result.append(n)
        if len(result)>5000:raise ValidationError('Maximum 5000 blocked numbers.')
        return '\n'.join(sorted(set(result)))

def cfg_context(conf):
    return dict(conf=conf,configured=provider_configured(),live_ready=live_ready(),auto_ready=automatic_ready())

@manager_required
def history(request):
    conf=SmsSettings.get_solo()
    qs=SmsMessage.objects.all()
    start=request.GET.get('start','')
    end=request.GET.get('end','')
    from django.utils.dateparse import parse_date
    try:
        if start and parse_date(start):qs=qs.filter(created_at__date__gte=parse_date(start))
        if end and parse_date(end):qs=qs.filter(created_at__date__lte=parse_date(end))
    except ValueError:pass
    q=request.GET.get('q','').strip()[:100]
    if q:
        qs=qs.filter(Q(phone__icontains=normalize_phone(q) or q)|Q(reference__icontains=q)|Q(customer__icontains=q))
    event=request.GET.get('event','')
    status=request.GET.get('status','')
    if event in dict(SmsMessage.EVENTS):qs=qs.filter(event=event)
    if status in dict(SmsMessage.STATUSES):qs=qs.filter(status=status)
    campaign=request.GET.get('campaign','')
    if campaign.isdigit() and len(campaign)<18:qs=qs.filter(campaign_id=int(campaign))
    else:campaign=''
    counts=dict(qs.order_by().values_list('status').annotate(n=Count('pk')))
    page=Paginator(qs,40).get_page(request.GET.get('page'))
    return render(request,'sms_history.html',dict(**cfg_context(conf),campaign=campaign,page=page,start=start,end=end,q=q,event=event,status=status,
                    total=sum(counts.values()),delivered=counts.get('delivered',0),pending=sum(counts.get(s,0) for s in ('queued','sending','accepted')),
                    review=sum(counts.get(s,0) for s in ('failed','undelivered','unknown')),simulated=counts.get('simulated',0),
                    events=SmsMessage.EVENTS,statuses=SmsMessage.STATUSES,manual_key=uuid4()))

@admin_required
def configure(request, section='settings'):
    conf=SmsSettings.get_solo()
    fields={'settings':['sender','mode','blocked_numbers'], 'automations':['sale_enabled','credit_enabled','repayment_enabled'], 'templates':['sale_template','credit_template','repayment_template']}[section]
    PartForm=forms.modelform_factory(SmsSettings, form=SettingsForm, fields=fields)
    form=PartForm(request.POST if request.method=='POST' else None,instance=conf)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            conf=form.save()
            queued=SmsMessage.all_objects.filter(status='queued')
            queued.exclude(sender=conf.sender).update(status='skipped',reason='Sender name changed before submission.')
            if conf.mode!='live':
                queued.update(status='skipped',reason='SMS mode switched off or to test.')
            else:
                for flag,events in [(conf.sale_enabled,['sale']),(conf.credit_enabled,['credit','manual_credit']),(conf.repayment_enabled,['repayment','manual_repayment'])]:
                    if not flag:queued.filter(event__in=events).update(status='skipped',reason='Automatic notification disabled.')
                queued.filter(phone__in=conf.blocked_numbers.split()).update(status='skipped',reason='Recipient opted out.')
        messages.success(request,t(request,'Mipangilio ya SMS imehifadhiwa.','SMS settings saved.'))
        return redirect('sms_'+section)
    previews={}
    for k in ('sale','credit','repayment'):
        previews[k]=render_message(getattr(conf,k+'_template'),name='Mteja',amount='25,000',balance='10,000',method='taslimu',receipt='CS-000001',branch=request.branch.name[:40],business='KIJO FOOD LOVERS')
    from .models import SmsTemplate
    return render(request,'sms_'+section+'.html',dict(**cfg_context(conf),form=form,previews=previews,templates=SmsTemplate.objects.all()))

@admin_required
def manual_send(request):
    if request.method!='POST':return redirect('sms_compose')
    conf=SmsSettings.get_solo()
    phone=normalize_phone(request.POST.get('phone'))
    original=request.POST.get('body','').strip()
    body=gsm_text(original)
    try:key=UUID(request.POST.get('key',''))
    except (ValueError,TypeError,AttributeError):key=None
    if not phone or not body or body!=original or segments(body)>3 or not key or request.POST.get('confirm')!='yes':
        messages.error(request,t(request,'Hakiki namba, ujumbe na uthibitisho.','Check the mobile number, message and confirmation.'))
        return redirect('sms_history')
    mode='test' if getattr(settings,'KIJO_DEMO',False) else conf.mode
    if conf.mode=='off' or mode=='live' or phone in conf.blocked_numbers.split() or SmsContact.objects.filter(phone=phone,opted_in=False).exists():
        messages.error(request,t(request,'SMS imezimwa au namba imezuiwa.','SMS disabled, unavailable or recipient opted out.'))
        return redirect('sms_history')
    status='simulated' if mode=='test' else 'queued'
    SmsMessage.all_objects.get_or_create(event_key=f'manual:{key}',defaults=dict(event='manual',branch=request.branch,
            sender=conf.sender,phone=phone,body=body,segments=segments(body),mode=mode,status=status,
            created_by=request.user,reference='MANUAL',reason='Test mode - nothing sent.' if status=='simulated' else ''))
    messages.success(request,t(request,'Ujumbe umehifadhiwa. Angalia historia.','Message recorded. Check history.'))
    return redirect('sms_history')

@admin_required
@require_POST
def retry(request,pk):
    with transaction.atomic():
        msg=get_object_or_404(SmsMessage.objects.select_for_update(),pk=pk)
        conf=SmsSettings.get_solo()
        if (msg.mode!='live' or conf.mode!='live' or not live_ready() or msg.status not in ('failed','undelivered')
            or (msg.campaign_id and msg.sender!=conf.sender) or not eligible(msg) or msg.phone in conf.blocked_numbers.split() or msg.created_at < timezone.now()-timedelta(hours=24)
            or (msg.event!='manual' and not automatic_ready()) or request.POST.get('confirm')!='yes'):
            messages.error(request,t(request,'Ujumbe huu hauwezi kutumwa tena.','This message cannot be retried.'))
        else:
            msg.status='queued';msg.sender=conf.sender;msg.reason='';msg.provider_id='';msg.accepted_at=None;msg.last_checked_at=None
            msg.save(update_fields=['status','sender','reason','provider_id','accepted_at','last_checked_at'])
            messages.success(request,t(request,'Ujumbe umepangwa kutumwa tena.','Message queued for retry.'))
    return redirect('sms_history')

@admin_required
@require_GET
def credit_balance(request):
    value=balance()
    return JsonResponse({'ok':value is not None,'balance':str(value) if value is not None else None})
