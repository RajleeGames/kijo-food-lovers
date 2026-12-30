"""Branch-scoped manual campaigns: compose, review, confirm, queue, audit."""
import re
from datetime import timedelta
from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .decorators import admin_required, manager_required
from .models import SmsSettings, SmsMessage, SmsContact, SmsCampaign, SmsTemplate, Customer
from .sms import normalize_phone, gsm_text, segments, live_ready
from .sms_views import cfg_context, t

LIMIT=500

def notify(request, sw, en, error=False):
    (messages.error if error else messages.success)(request,t(request,sw,en))

def mode_of(conf):
    return 'off' if conf.mode=='off' else ('test' if getattr(settings,'KIJO_DEMO',False) else conf.mode)

def stats(qs):
    counts=dict(qs.order_by().values_list('status').annotate(n=Count('pk')))
    return dict(total=sum(counts.values()),delivered=counts.get('delivered',0),
        pending=sum(counts.get(k,0) for k in ('queued','sending','accepted')),
        review=sum(counts.get(k,0) for k in ('failed','undelivered','unknown')),
        simulated=counts.get('simulated',0),skipped=counts.get('skipped',0))

@manager_required
def hub(request):
    qs=SmsMessage.objects.all()
    today=qs.filter(created_at__date=timezone.localdate())
    return render(request,'sms_dashboard.html',dict(**cfg_context(SmsSettings.get_solo()),**stats(qs),
        recent=qs[:7],today=today.count(),used=qs.filter(status__in=['accepted','delivered','undelivered']).aggregate(n=Sum('segments'))['n'] or 0,
        contact_count=SmsContact.objects.count(),opted_count=SmsContact.objects.filter(opted_in=True).count(),
        draft_count=SmsCampaign.objects.filter(state='draft').count()))

def valid_body(body):
    return bool(body and len(body)<=459 and gsm_text(body)==body and 0<segments(body)<=3)

def allowed_contacts(conf):
    return SmsContact.objects.filter(opted_in=True).exclude(phone__in=conf.blocked_numbers.split())

@admin_required
def compose(request):
    conf=SmsSettings.get_solo()
    context=dict(**cfg_context(conf),contacts=allowed_contacts(conf)[:LIMIT],contact_total=allowed_contacts(conf).count(),
        templates=SmsTemplate.objects.filter(active=True),title='',body='',numbers='',selected=[],source='manual')
    if request.method=='POST':
        title=request.POST.get('title','').strip()
        body=request.POST.get('body','').strip()
        numbers=request.POST.get('numbers','')
        selected=request.POST.getlist('contacts')
        source=request.POST.get('source','manual')
        context.update(title=title,body=body,numbers=numbers,selected=selected,source=source)
        errors=[]; rows={}; invalid=[]; blocked=[]
        if not title or len(title)>120:errors.append(t(request,'Weka jina la ujumbe (herufi 120).','Enter a campaign name (up to 120 characters).'))
        if not valid_body(body):errors.append(t(request,'Weka ujumbe wa kawaida, hadi SMS 3. Usitumie emoji.','Use plain SMS text, up to 3 segments. Avoid emoji.'))
        if mode_of(conf)=='off' or (mode_of(conf)=='live' and not live_ready()):errors.append(t(request,'Huduma ya SMS haiko tayari.','SMS service is unavailable.'))
        if source=='manual':
            if len(numbers)>20000:errors.append(t(request,'Namba ni nyingi sana.','Too many numbers.'))
            else:
                parts=[x.strip() for x in re.split(r'[\n,;]+',numbers) if x.strip()]
                if len(parts)>LIMIT:errors.append(t(request,'Idadi ya juu ni namba 500.','Maximum 500 numbers.'))
                else:
                    for raw in parts:
                        phone=normalize_phone(raw)
                        if not phone:invalid.append(raw[:40]);continue
                        rows[phone]={'phone':phone,'name':'','contact':None}
                    saved={c.phone:c for c in SmsContact.objects.filter(phone__in=rows)}
                    for phone,row in rows.items():
                        c=saved.get(phone)
                        if phone in conf.blocked_numbers.split() or (c and not c.opted_in):blocked.append(phone)
                        elif c:row.update(name=c.name,contact=c.pk)
        elif source in ('selected','all'):
            if source=='all':
                contacts=list(allowed_contacts(conf)[:LIMIT+1])
                if len(contacts)>LIMIT:errors.append(t(request,'Chagua hadi namba 500 kwa ujumbe mmoja.','Choose up to 500 recipients per campaign.'))
            else:
                ids={k for k in selected if k.isdigit() and len(k)<18}
                contacts=list(allowed_contacts(conf).filter(pk__in=ids)[:LIMIT+1])
                if len(contacts)!=len(set(selected)):errors.append(t(request,'Baadhi ya namba haziruhusiwi.','Some selected contacts are unavailable or opted out.'))
            for c in contacts:rows[c.phone]={'phone':c.phone,'name':c.name,'contact':c.pk}
        else:errors.append(t(request,'Chagua wapokeaji.','Choose recipients.'))
        if invalid:errors.append(t(request,'Namba zisizo sahihi: ','Invalid numbers: ')+', '.join(invalid[:10]))
        if blocked:errors.append(t(request,'Namba zisizoruhusiwa: ','Opted-out or blocked numbers: ')+', '.join(blocked[:10]))
        if not rows or len(rows)>LIMIT:errors.append(t(request,'Weka wapokeaji 1 hadi 500.','Choose 1 to 500 recipients.'))
        if not errors:
            campaign=SmsCampaign.objects.create(branch=request.branch,title=title,body=body,sender=conf.sender,
                mode=mode_of(conf),recipients=list(rows.values()),created_by=request.user)
            return redirect('sms_campaign_detail',pk=campaign.pk)
        context['errors']=errors
    return render(request,'sms_compose.html',context)

@manager_required
def campaigns(request):
    qs=SmsCampaign.objects.all()
    q=request.GET.get('q','').strip()[:120]; state=request.GET.get('state','')
    if q:qs=qs.filter(Q(title__icontains=q)|Q(created_by__username__icontains=q))
    if state in ('draft','submitted','cancelled'):qs=qs.filter(state=state)
    qs=qs.order_by('-created_at','-pk').annotate(delivered=Count('messages',filter=Q(messages__status='delivered')),
        pending=Count('messages',filter=Q(messages__status__in=['queued','sending','accepted'])),
        failed=Count('messages',filter=Q(messages__status__in=['failed','undelivered','unknown'])),
        simulated=Count('messages',filter=Q(messages__status='simulated')))
    return render(request,'sms_campaigns.html',dict(page=Paginator(qs,30).get_page(request.GET.get('page')),q=q,state=state))

@manager_required
def campaign_detail(request,pk):
    c=get_object_or_404(SmsCampaign.objects,pk=pk)
    logs=SmsMessage.objects.filter(campaign=c)
    return render(request,'sms_campaign_detail.html',dict(c=c,segment_count=segments(c.body),
        credit_count=segments(c.body)*c.recipient_count,**stats(logs),
        queued=logs.filter(status='queued').count(),logs=logs))

@admin_required
@require_POST
def confirm(request,pk):
    with transaction.atomic():
        c=get_object_or_404(SmsCampaign.objects.select_for_update(),pk=pk)
        conf=SmsSettings.get_solo()
        if c.state!='draft':return redirect('sms_campaign_detail',pk=pk)
        if request.POST.get('confirm')!='yes':
            notify(request,'Thibitisha ujumbe na ruhusa ya wapokeaji.','Confirm the message and recipient permission.',True)
        elif c.created_at<timezone.now()-timedelta(hours=24) or c.mode!=mode_of(conf) or c.sender!=conf.sender or c.mode=='off' or (c.mode=='live' and not live_ready()):
            notify(request,'Hali ya SMS imebadilika au ujumbe umepitwa na muda. Andaa mpya.','SMS configuration changed or draft expired. Create a new draft.',True)
        else:
            contacts={x.phone:x for x in SmsContact.objects.filter(phone__in=[r['phone'] for r in c.recipients])}
            for r in c.recipients:
                x=contacts.get(r['phone'])
                if r['phone'] in conf.blocked_numbers.split() or (x and not x.opted_in) or (r.get('contact') and (not x or x.pk!=r['contact'])):
                    notify(request,'Ruhusa ya mpokeaji imebadilika. Andaa ujumbe mpya.','Recipient permission changed. Create a new draft.',True)
                    return redirect('sms_campaign_detail',pk=pk)
            status='simulated' if c.mode=='test' else 'queued'
            SmsMessage.all_objects.bulk_create([SmsMessage(branch=request.branch,campaign=c,event='manual',
                event_key=f'campaign:{c.pk}:{r["phone"]}',reference=c.number,customer=r['name'],phone=r['phone'],
                sender=c.sender,body=c.body,segments=segments(c.body),mode=c.mode,status=status,
                created_by=request.user,reason='Test mode - nothing sent.' if status=='simulated' else '') for r in c.recipients])
            c.state='submitted';c.confirmed_at=timezone.now();c.save(update_fields=['state','confirmed_at'])
            notify(request,'SMS zimehifadhiwa. Angalia hali yake kwenye historia.','Messages recorded. Track their status in history.')
    return redirect('sms_campaign_detail',pk=pk)

@admin_required
@require_POST
def cancel(request,pk):
    with transaction.atomic():
        c=get_object_or_404(SmsCampaign.objects.select_for_update(),pk=pk)
        if c.state in ('draft','submitted'):
            SmsMessage.objects.filter(campaign=c,status='queued').update(status='skipped',reason='Campaign cancelled before submission.')
            c.state='cancelled';c.save(update_fields=['state'])
            notify(request,'Ujumbe uliokuwa unasubiri umesitishwa.','Draft or remaining queued messages cancelled.')
    return redirect('sms_campaign_detail',pk=pk)

@manager_required
def contacts(request):
    qs=SmsContact.objects.all();q=request.GET.get('q','').strip()[:120]; status=request.GET.get('status','')
    if q:qs=qs.filter(Q(name__icontains=q)|Q(phone__icontains=normalize_phone(q) or q))
    if status in ('yes','no'):qs=qs.filter(opted_in=status=='yes')
    return render(request,'sms_contacts.html',dict(page=Paginator(qs,40).get_page(request.GET.get('page')),q=q,status=status,
        blocked=SmsSettings.get_solo().blocked_numbers.split()))

@admin_required
def contact_edit(request,pk=None):
    c=get_object_or_404(SmsContact.objects,pk=pk) if pk else SmsContact(branch=request.branch)
    errors=[]
    if request.method=='POST':
        name=request.POST.get('name','').strip();phone=normalize_phone(request.POST.get('phone',''))
        if not name or len(name)>120 or not phone:errors.append(t(request,'Weka jina na namba sahihi.','Enter a name and valid Tanzanian mobile number.'))
        elif SmsContact.objects.filter(phone=phone).exclude(pk=c.pk).exists():errors.append(t(request,'Namba hii tayari ipo.','This number already exists.'))
        else:
            c.name=name;c.phone=phone;c.opted_in=request.POST.get('opted_in')=='yes';c.save()
            notify(request,'Mawasiliano yamehifadhiwa.','Contact saved.')
            return redirect('sms_contacts')
    return render(request,'sms_contact_edit.html',dict(c=c,errors=errors))

@admin_required
@require_POST
def sync_contacts(request):
    created=0
    for c in Customer.objects.filter(is_active=True).exclude(phone='').iterator():
        phone=normalize_phone(c.phone)
        if phone:
            _,new=SmsContact.objects.get_or_create(branch=request.branch,phone=phone,defaults={'name':c.name,'source':'customer','opted_in':False})
            created+=int(new)
    notify(request,f'Mawasiliano mapya: {created}. Thibitisha ruhusa kabla ya kutuma.',f'{created} new contacts. Verify permission before sending.')
    return redirect('sms_contacts')

@admin_required
def template_edit(request,pk=None):
    obj=get_object_or_404(SmsTemplate.objects,pk=pk) if pk else SmsTemplate(branch=request.branch)
    errors=[]
    if request.method=='POST':
        obj.title=request.POST.get('title','').strip();obj.body=request.POST.get('body','').strip();obj.active=request.POST.get('active')=='yes'
        if not obj.title or len(obj.title)>80 or not valid_body(obj.body):errors.append(t(request,'Weka jina na ujumbe sahihi (SMS 3).','Enter a valid name and plain message (up to 3 segments).'))
        else:
            obj.save();notify(request,'Ujumbe umehifadhiwa.','Template saved.');return redirect('sms_templates')
    return render(request,'sms_template_edit.html',dict(obj=obj,errors=errors))
