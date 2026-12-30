"""Transactional Beem SMS outbox. Network calls are made outside POS transactions."""
import base64
import json
import re
import string
import unicodedata
import urllib.request
import urllib.error
import urllib.parse
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from .models import SmsSettings, SmsMessage, Sale, CustomerPayment, PersonalReceivable, PersonalReceivablePayment
from .branch_context import current_branch_id

SEND_URL = 'https://apisms.beem.africa/v1/send'
BALANCE_URL = 'https://apisms.beem.africa/public/v1/vendors/balance'
DLR_URL = 'https://dlrapi.beem.africa/public/v1/delivery-reports'
FIELDS = ('name','amount','balance','method','receipt','branch','business')
METHODS = {'cash':'taslimu','mobile_money':'pesa kwa simu','bank':'benki','debt':'mkopo'}
GSM = set(string.ascii_letters+string.digits+" @£$¥èéùìòÇ\n\rØøÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ!\"#¤%&'()*+,-./:;<=>?¡ÄÖÑÜ§¿äöñüà")
EXT = set('^{}\\[~]|€')

def normalize_phone(raw):
    raw=str(raw or '').strip()
    if not raw or not re.fullmatch(r'\+?[0-9 ()-]+',raw):
        return ''
    digits=re.sub(r'[^0-9]','',raw)
    if digits.startswith('00'): digits=digits[2:]
    if re.fullmatch(r'0[67][0-9]{8}',digits): digits='255'+digits[1:]
    elif re.fullmatch(r'[67][0-9]{8}',digits): digits='255'+digits
    return digits if re.fullmatch(r'255[67][0-9]{8}',digits) else ''

def gsm_text(text):
    out=[]
    for c in str(text):
        if c in GSM or c in EXT:
            out.append(c)
        else:
            replacement=unicodedata.normalize('NFKD',c).encode('ascii','ignore').decode()
            out.append(''.join(x for x in replacement if x in GSM or x in EXT) or ' ')
    return ''.join(out).strip()

def segments(text):
    count=sum(2 if c in EXT else 1 for c in text)
    return 0 if not count else (1 if count<=160 else (count+152)//153)

def validate_template(text):
    try:
        for _,field,spec,conversion in string.Formatter().parse(text):
            if field is not None and (field not in FIELDS or spec or conversion):
                raise ValueError
        sample=text.format(**{f: 'Example' for f in FIELDS})
    except (ValueError, KeyError, IndexError):
        raise ValidationError('Use only the listed message placeholders.')
    if not gsm_text(sample) or len(text)>300 or segments(gsm_text(sample))>3:
        raise ValidationError('Enter a message of at most three SMS parts.')
    return text

def provider_configured():
    return bool(settings.KIJO_BEEM_API_KEY and settings.KIJO_BEEM_SECRET_KEY)

def live_ready():
    return not getattr(settings,'KIJO_DEMO',False) and bool(settings.KIJO_SMS_LIVE_ENABLED and provider_configured())

def automatic_ready():
    return live_ready() and settings.KIJO_SMS_AUTOMATION_ENABLED

def money(value):
    return f'{Decimal(value):,.2f}'.rstrip('0').rstrip('.')

def render_message(template, **values):
    validate_template(template)
    return gsm_text(template.format(**{f:values.get(f,'') for f in FIELDS}))

def _enqueue(*, event, source_id, branch, actor, name, phone, reference, amount, balance=0, method=''):
    conf=SmsSettings.get_solo()
    family='sale' if event=='sale' else ('credit' if event in ('credit','manual_credit') else 'repayment')
    if conf.mode=='off' or not getattr(conf,family+'_enabled'):
        return None
    mode='test' if getattr(settings,'KIJO_DEMO',False) else conf.mode
    normalized=normalize_phone(phone)
    values=dict(name=(name or 'Mteja').strip()[:32] or 'Mteja',amount=money(amount),balance=money(balance),
                method=METHODS.get(method,''),receipt=reference,branch=branch.name[:40])
    from .models import ShopSettings
    values['business']=ShopSettings.get_solo().name[:45]
    try:
        body=render_message(getattr(conf,family+'_template'),**values)
    except ValidationError:
        body=''
    status='queued';reason=''
    if not normalized:
        status='skipped';reason='No valid Tanzanian mobile number.'
    elif normalized in conf.blocked_numbers.split():
        status='skipped';reason='Recipient has opted out.'
    elif not body or segments(body)>3:
        status='skipped';reason='Invalid SMS template or longer than three SMS parts.'
    elif mode=='test':
        status='simulated';reason='Test mode - nothing sent.'
    elif not automatic_ready():
        status='skipped';reason='Live automation is not enabled on the server.'
    return SmsMessage.all_objects.get_or_create(event_key=f'{event}:{source_id}',defaults=dict(
        event=event,source_id=source_id,branch=branch,created_by=actor,customer=name or '',phone=normalized,
        reference=reference,sender=conf.sender,body=body,segments=min(segments(body),999),mode=mode,status=status,reason=reason))[0]

def queue_sale(sale, phone=''):
    return _enqueue(event='credit' if sale.payment_method=='debt' else 'sale',source_id=sale.pk,branch=sale.branch,
                    actor=sale.cashier,name=sale.customer_name,phone=phone,reference=sale.receipt_no,
                    amount=sale.grand_total,method=sale.payment_method)

def queue_payment(payment):
    return _enqueue(event='repayment',source_id=payment.pk,branch=payment.branch,actor=payment.received_by,
                    name=payment.customer.name,phone=payment.customer.phone,reference=f'PAY-{payment.pk:06d}',
                    amount=payment.amount,balance=payment.customer.current_balance,method=payment.method)

def queue_receivable(receivable):
    return _enqueue(event='manual_credit',source_id=receivable.pk,branch=receivable.branch,actor=receivable.created_by,
                    name=receivable.name,phone=receivable.phone,reference=receivable.reference,amount=receivable.amount_owed)

def queue_receivable_payment(payment):
    r=payment.receivable
    return _enqueue(event='manual_repayment',source_id=payment.pk,branch=r.branch,actor=payment.received_by,name=r.name,
                    phone=r.phone,reference=f'RP-{payment.pk:06d}',amount=payment.amount,balance=r.balance,method=payment.method)

def eligible(message):
    if message.event=='manual':
        from .models import SmsContact
        if SmsContact.all_objects.filter(branch_id=message.branch_id, phone=message.phone, opted_in=False).exists():
            return False
        if message.campaign_id:
            campaign=message.campaign
            if campaign.state!='submitted':return False
            row=next((r for r in campaign.recipients if r['phone']==message.phone),None)
            if not row:return False
            if row.get('contact') and not SmsContact.all_objects.filter(pk=row['contact'],branch_id=message.branch_id,phone=message.phone,opted_in=True).exists():return False
        return True
    if message.event in ('sale','credit'):
        return Sale.all_objects.filter(pk=message.source_id,branch_id=message.branch_id,status='completed').exists()
    if message.event=='repayment':
        return CustomerPayment.all_objects.filter(pk=message.source_id,branch_id=message.branch_id,is_voided=False).exists()
    if message.event=='manual_credit':
        return PersonalReceivable.all_objects.filter(pk=message.source_id,branch_id=message.branch_id).exists()
    if message.event=='manual_repayment':
        return PersonalReceivablePayment.all_objects.filter(pk=message.source_id,receivable__branch_id=message.branch_id).exists()
    return False

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

def provider_request(url, payload=None):
    token=base64.b64encode(f'{settings.KIJO_BEEM_API_KEY}:{settings.KIJO_BEEM_SECRET_KEY}'.encode()).decode()
    req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload is not None else None,
                               headers={'Authorization':'Basic '+token,'Content-Type':'application/json','Accept':'application/json','User-Agent':'KIJO-FOOD-LOVERS/6'})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req,timeout=10) as response:
            return response.status,json.loads(response.read(65537))
    except urllib.error.HTTPError as exc:
        try: body=json.loads(exc.read(65537))
        except (ValueError, OSError): body={}
        return exc.code,body
    except (OSError,ValueError,TypeError):
        return 0,{}

# Confirmed rejection codes; an ambiguous result is never automatically retried.
REJECT = {101:'Invalid number',102:'Insufficient credits',104:'Missing parameters',109:'Invalid message',110:'Unsupported characters',
          111:'Sender ID not active',112:'Invalid schedule',113:'Invalid request',114:'Recipient limit',
          115:'Missing number',116:'Invalid reference',117:'Invalid schedule',118:'Invalid encoding',
          119:'Missing recipients',120:'Invalid credentials',121:'Invalid sender ID'}

def _complete(pk,**changes):
    SmsMessage.all_objects.filter(pk=pk,status='sending').update(**changes)

def process_one():
    if not live_ready():
        return False
    now=timezone.now()
    with transaction.atomic():
        SmsMessage.all_objects.filter(status='sending',attempted_at__lt=now-timedelta(minutes=5)).update(status='unknown',reason='Interrupted send. Check Beem history before taking action.')
        msg=SmsMessage.all_objects.select_for_update().filter(status='queued',mode='live').order_by('created_at','pk').first()
        if msg is None:
            return False
        conf=SmsSettings.get_solo()
        family='sale' if msg.event=='sale' else ('credit' if msg.event in ('credit','manual_credit') else 'repayment')
        enabled=msg.event=='manual' or (automatic_ready() and getattr(conf,family+'_enabled'))
        if conf.mode!='live' or msg.sender!=conf.sender or not enabled or not eligible(msg) or msg.phone in conf.blocked_numbers.split() or msg.created_at < now-timedelta(hours=24):
            msg.status='skipped';msg.reason='Disabled, expired, opted out or transaction reversed before submission.'
            msg.save(update_fields=['status','reason'])
            return True
        msg.status='sending';msg.attempted_at=now;msg.attempts+=1
        msg.save(update_fields=['status','attempted_at','attempts'])
    payload=dict(source_addr=msg.sender,schedule_time='',encoding=0,message=msg.body,
                 recipients=[{'recipient_id':1,'dest_addr':msg.phone}],job_name=f'KIJO-{msg.pk}')
    http,body=provider_request(SEND_URL,payload)
    if not isinstance(body,dict): body={}
    try: code=int(body.get('code',0))
    except (TypeError,ValueError): code=0
    try: valid=int(body.get('valid',0)); opted=int(body.get('opted_out',0))
    except (TypeError,ValueError): valid=opted=0
    request_id=str(body.get('request_id') or '')[:100]
    if 200<=http<300 and body.get('successful') is True and code==100 and valid>=1 and request_id:
        _complete(msg.pk,status='accepted',provider_id=request_id,accepted_at=timezone.now(),reason='')
    elif opted>0:
        _complete(msg.pk,status='skipped',reason='Recipient opted out at provider.')
    elif code!=103 and (code in REJECT or http in (400,401,403,422)):
        _complete(msg.pk,status='failed',reason=f'Beem rejected: {REJECT.get(code,"HTTP "+str(http))}.')
    elif 200<=http<300 and code==100 and 'valid' in body and valid==0 and body.get('successful') is True:
        _complete(msg.pk,status='skipped',reason='Provider accepted no valid recipients.')
    else:
        _complete(msg.pk,status='unknown',reason='Submission status uncertain. Check Beem history before retrying.')
    return True

def refresh_delivery(msg):
    if not live_ready() or msg.status!='accepted' or not msg.provider_id or not msg.accepted_at or msg.accepted_at>timezone.now()-timedelta(minutes=5):
        return False
    query=urllib.parse.urlencode({'dest_addr':msg.phone,'request_id':msg.provider_id})
    http,body=provider_request(DLR_URL+'?'+query)
    update={'last_checked_at':timezone.now()}
    if http==200 and isinstance(body,list):
        for item in body:
            if isinstance(item,dict) and str(item.get('request_id'))==msg.provider_id and str(item.get('dest_addr'))==msg.phone:
                state=str(item.get('status','')).upper()
                if state in ('DELIVERED','UNDELIVERED'):
                    update['status']=state.lower()
                    update['reason']='' if state=='DELIVERED' else 'Beem reports not delivered.'
                break
    SmsMessage.all_objects.filter(pk=msg.pk,status='accepted').update(**update)
    return True

def poll_delivery(limit=10):
    if not live_ready(): return 0
    now=timezone.now()
    from django.db.models import Q
    candidates=SmsMessage.all_objects.filter(status='accepted',accepted_at__lte=now-timedelta(minutes=5)).filter(
        Q(last_checked_at__isnull=True)|Q(last_checked_at__lte=now-timedelta(minutes=5))).order_by('accepted_at')[:limit]
    return sum(bool(refresh_delivery(msg)) for msg in candidates)

def balance():
    if not live_ready(): return None
    http,body=provider_request(BALANCE_URL)
    try:
        value=Decimal(str(body['data']['credit_balance']))
        return value if http==200 and value.is_finite() and value>=0 else None
    except (KeyError,TypeError,ValueError,InvalidOperation):
        return None
