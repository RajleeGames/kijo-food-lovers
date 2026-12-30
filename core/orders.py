import json
from uuid import UUID
from django.contrib import messages
from django.conf import settings
from django.contrib.auth.views import LoginView
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.core.exceptions import ObjectDoesNotExist
from django.http import JsonResponse,HttpResponse
from django.shortcuts import render,redirect,get_object_or_404
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from django.db import transaction,IntegrityError
from django.db.models import Q, Sum, Count, F, OuterRef, Subquery, DecimalField, Value, Case, When, CharField
from django.db.models.functions import Coalesce
from django.utils import timezone
from .models import Order,Line,ProductUnit,StockBatch
from .checkout import act,place,Problem,number,check,reserved,convert,order_version
from .receipt_print import order_receipt
from .services import StockError
from decimal import Decimal
from datetime import date

signin=LoginView.as_view(template_name='registration/login.html',redirect_authenticated_user=True)

@require_POST
def language(request):
    request.session['lang']='en' if request.POST.get('lang')=='en' else 'sw'
    url=request.POST.get('back','/')
    return redirect(url if url.startswith('/') and url_has_allowed_host_and_scheme(url,{request.get_host()}) else '/')

def error(r,e):
    sw,en=e.args if isinstance(e,Problem) else ('Hakiki bei, stoo na taarifa za oda.','Check the order, prices and stock.')
    return en if r.session.get('lang')=='en' else sw

@login_required
@require_POST
def submit(r):
    try:
        d=r.POST
        cart=json.loads(d['cart_json'],parse_float=Decimal)
        rows={}
        discounts={}
        for x in cart:
            uid=int(x['unit_id'])
            rows[uid]=str(number(str(x['quantity']))+Decimal(rows.get(uid,'0')))
            discounts[uid]=str(number(str(x.get('discount',0)),2,True)+Decimal(discounts.get(uid,'0')))
        o=place(r.user,UUID(d['key']),d.get('customer_name','').strip(),rows,discounts,d.get('sale_discount','0'),d.get('customer_phone',''))
        return JsonResponse(dict(ok=True,url=f'/order/{o.pk}/?print=1'))
    except (Problem,KeyError,ValueError,TypeError,IntegrityError,OverflowError) as e:
        return JsonResponse(dict(ok=False,error=error(r,e)),status=400)

def order_queryset():
    money_field = DecimalField(max_digits=18, decimal_places=2)
    lines = Line.objects.filter(order_id=OuterRef('pk')).order_by().values('order_id')
    return Order.objects.annotate(
        order_value=Coalesce(Subquery(lines.annotate(amount_sum=Sum('amount')).values('amount_sum'), output_field=money_field), Value(Decimal('0')), output_field=money_field)-F('bill_discount'),
        line_count=Coalesce(Subquery(lines.annotate(count=Count('pk')).values('count')),Value(0)),
        effective_status=Case(When(sale__status='voided', then=Value('voided')), default=F('status'), output_field=CharField())
    )

STATUS_INFO = (
    ('pending', 'Za kukagua', 'Awaiting verification'),
    ('verified', 'Za kulipwa', 'Awaiting payment'),
    ('paid', 'Zimelipwa', 'Paid'),
    ('credit', 'Mkopo', 'Credit'),
    ('cancelled', 'Zimefutwa', 'Cancelled'),
    ('voided', 'Mauzo yaliyofutwa', 'Voided'),
)

def status_totals(query):
    groups = {row['effective_status']: row for row in query.order_by().values('effective_status').annotate(count=Count('pk'),total=Sum('order_value'))}
    return [dict(key=key,sw=sw,en=en,count=groups.get(key,{}).get('count',0),total=groups.get(key,{}).get('total',Decimal(0))) for key,sw,en in STATUS_INFO]

def dashboard_orders():
    stats=status_totals(order_queryset().filter(status__in=['pending','verified']))
    return dict(pending=stats[0],verified=stats[1],total=stats[0]['total']+stats[1]['total'])

@login_required
def listing(r):
    qs=order_queryset()
    status=r.GET.get('status','')
    start=r.GET.get('start','') or r.GET.get('day','')
    end=r.GET.get('end','') or r.GET.get('day','')
    q=r.GET.get('q','').strip()[:150]
    for value,lookup in [(start,'created__date__gte'),(end,'created__date__lte')]:
        if not value:
            continue
        try:
            qs=qs.filter(**{lookup:date.fromisoformat(value)})
        except ValueError:
            qs=qs.none()
    if q:
        ref=q.upper().removeprefix('ORD-')
        terms=Q(customer__icontains=q)|Q(phone__icontains=q)|Q(clerk__username__icontains=q)|Q(sale__receipt_no__icontains=q)
        if ref.isascii() and ref.isdecimal() and len(ref)<16:
            terms |= Q(pk=int(ref))
        qs=qs.filter(terms)
    stats=status_totals(qs)
    open_total=stats[0]['total']+stats[1]['total']
    if status in dict((k,e) for k,_,e in STATUS_INFO):
        qs=qs.filter(effective_status=status)
    sort=r.GET.get('sort','newest')
    sorting={'newest':('-pk',),'oldest':('pk',),'amount':('-order_value','-pk')}
    orders=Paginator(qs.select_related('clerk','sale','verified_by','sale__cashier').order_by(*sorting.get(sort,sorting['newest'])),30).get_page(r.GET.get('page'))
    return render(r,'orders.html',dict(orders=orders,stats=stats,open_total=open_total,start=start,end=end,q=q,status=status,sort=sort,today=timezone.localdate().isoformat()))

def order_units():
    stock = dict(StockBatch.objects.values('product_id').annotate(total=Sum('quantity_remaining_base')).values_list('product_id','total'))
    held = dict(Line.objects.filter(order__status__in=['pending','verified']).values('unit__product_id').annotate(total=Sum('base')).values_list('unit__product_id','total'))
    choices = []
    for unit in ProductUnit.objects.filter(is_active=True,product__is_active=True,selling_price__gt=0).select_related('product'):
        available = (stock.get(unit.product_id) or Decimal(0)) - (held.get(unit.product_id) or Decimal(0))
        if available > 0:
            choices.append(dict(id=unit.pk, label=f'{unit.product.name} · {unit.name}', price=unit.selling_price,
                                available=available, base_unit=unit.product.base_unit, conversion=unit.conversion_to_base))
    return choices


@login_required
def detail(r,pk):
    if r.method=='POST':
        get_object_or_404(Order, pk=pk)
        try:
            act(pk,r.user,r.POST)
        except (StockError,Problem,IntegrityError,ObjectDoesNotExist) as e:
            messages.error(r,error(r,e))
            return redirect('order',pk=pk)
        action = r.POST.get('action')
        if action == 'add':
            messages.success(r, 'Item added. Check all goods again and print the updated order.' if r.session.get('lang')=='en' else 'Bidhaa imeongezwa. Kagua zote tena na chapisha oda.')
        return redirect(r.path+('?print=1' if action=='pay' else ''))
    o=get_object_or_404(Order.objects.select_related('clerk','verified_by','cancelled_by','sale','sale__cashier').prefetch_related('lines__unit__product').filter(pk=pk))
    from .models import SmsMessage
    sms_log=SmsMessage.objects.filter(event__in=('sale','credit'),source_id=o.sale_id).first() if o.sale_id else None
    return render(r,'order.html',dict(o=o,sms_log=sms_log,line_count=len(o.lines.all()),item_discount=sum(x.discount for x in o.lines.all()),subtotal=sum(x.amount+x.discount for x in o.lines.all()),
                                    add_units=order_units() if o.status in ('pending','verified') else [],
                                    version=order_version(o),receipt=order_receipt(o,r.session.get('lang')=='en'),
                                    qz_printer_name=getattr(settings,'QZ_PRINTER_NAME','')))

class StockGuard:
    """Roll back writes that would invalidate an open reservation, including stock corrections."""
    def __init__(self,get_response):self.get_response=get_response
    def __call__(self,r):
        if r.method!='POST' or r.path in ('/login/','/language/','/qz/sign/','/branches/switch/'):return self.get_response(r)
        with transaction.atomic():
            response=self.get_response(r)
            if response.status_code>=400:
                transaction.set_rollback(True)
                return response
            stock = {(b['branch_id'], b['product_id']): b['total'] for b in
                     StockBatch.all_objects.values('branch_id','product_id').annotate(total=Sum('quantity_remaining_base'))}
            lines=Line.all_objects.filter(order__status__in=['pending','verified']).select_related('unit__product','order')
            held={}
            for line in lines:
                p=line.unit.product
                key=(line.order.branch_id,p.pk)
                held[key]=held.get(key,0)+line.base
                if not p.is_active or not line.unit.is_active or line.base!=line.unit.conversion_to_base*line.qty or stock.get(key,0)<held[key]:
                    transaction.set_rollback(True)
                    msg='Bidhaa imetengwa kwa oda. / Stock reserved by an open order.'
                    if r.headers.get('X-Requested-With')=='XMLHttpRequest' or r.path.endswith('/save/'):
                        return JsonResponse({'ok':False,'error':msg},status=409)
                    return HttpResponse(msg,status=409,content_type='text/plain')
            return response

class Language:
    def __init__(self,get_response):
        self.get_response=get_response
    def __call__(self,r):
        from django.utils.translation import override
        lang='en' if r.session.get('lang')=='en' else 'sw'
        r.LANGUAGE_CODE=lang
        with override(lang):
            return self.get_response(r)
