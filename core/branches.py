"""Branch administration and atomic FIFO stock transfers."""
from decimal import Decimal
from uuid import UUID, uuid4
from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction, IntegrityError
from django.db.models import Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .decorators import admin_required
from .branch_context import current_branch_id
from .checkout import convert, number, Problem, reserved
from .models import (Branch, Order, ShopSettings, Product, ProductUnit,
                     StockBatch, StockTransfer, TransferAllocation, StockAdjustment,
                     Sale, Expense, Customer, Purchase, PersonalReceivable)

ZERO = Decimal('0')

class BranchForm(forms.ModelForm):
    class Meta:
        model = Branch
        fields = ['name','code','address','phone']
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.widget.attrs['class'] = 'form-control'
        if self.instance.pk:
            self.fields['code'].disabled = True
    def clean_code(self):
        value = self.cleaned_data['code'].upper().strip()
        if not value or not all(c.isascii() and (c.isalnum() or c in '-_') for c in value):
            raise ValidationError('Use letters, numbers, - or _.')
        if Branch.objects.filter(code=value).exclude(pk=self.instance.pk).exists():
            raise ValidationError('Code already used.')
        return value

def message(request, sw, en):
    return en if request.session.get('lang')=='en' else sw

@admin_required
def listing(request):
    from .views import _date_range_from_request
    start, end = _date_range_from_request(request, month_default=True)
    rows = []
    for b in Branch.objects.all():
        sales = Sale.all_objects.filter(branch=b,status='completed',sold_at__date__range=(start,end))
        totals = sales.aggregate(sales=Sum('grand_total'), gross=Sum('profit_total'))
        expense = Expense.all_objects.filter(branch=b,expense_date__range=(start,end)).aggregate(v=Sum('amount'))['v'] or ZERO
        value = sum((x.quantity_remaining_base*x.unit_cost_base for x in StockBatch.all_objects.filter(branch=b,quantity_remaining_base__gt=0)), ZERO)
        rows.append(dict(branch=b,sales=totals['sales'] or ZERO, gross=totals['gross'] or ZERO,
                         expense=expense,profit=(totals['gross'] or ZERO)-expense,value=value,
                         orders=Order.all_objects.filter(branch=b,status__in=['pending','verified']).count(),
                         count=sales.count()))
    totals = {field:sum(r[field] for r in rows) for field in ('sales','gross','expense','profit','value','orders','count')}
    return render(request,'branches.html',dict(rows=rows,totals=totals,start=start,end=end))

@admin_required
def edit(request, pk=None):
    branch = get_object_or_404(Branch, pk=pk) if pk else None
    form = BranchForm(request.POST or None,instance=branch)
    if request.method=='POST' and form.is_valid():
        with transaction.atomic():
            b = form.save()
            shop=ShopSettings.get_solo()
            Order.all_objects.filter(branch=b,status__in=['pending','verified'],sale__isnull=True).update(shop=shop.receipt_snapshot(b))
        messages.success(request,message(request,'Tawi limehifadhiwa.','Branch saved.'))
        return redirect('branches')
    return render(request,'branch_form.html',dict(form=form,editing=branch))

@admin_required
@require_POST
def switch(request):
    branch=get_object_or_404(Branch,pk=request.POST.get('branch'),active=True)
    request.session['active_branch']=branch.pk
    return redirect('dashboard')

@transaction.atomic
def transfer_stock(user, dest, unit_id, raw, note='', key=None):
    if not (user.is_superuser or getattr(user.profile,'role','')=='admin'):
        raise ValidationError('Admin only.')
    source_id=current_branch_id()
    if source_id is None or source_id==dest.pk or not dest.active:
        raise ValidationError('Choose a different active branch.')
    unit=ProductUnit.objects.select_related('product').get(pk=unit_id,is_active=True,product__is_active=True)
    product=Product.objects.select_for_update().get(pk=unit.product_id)
    unit=ProductUnit.objects.select_related('product').get(pk=unit_id,is_active=True,product__is_active=True)
    qty=convert(unit,number(raw))
    key=UUID(str(key)) if key else uuid4()
    old=StockTransfer.objects.filter(key=key).first()
    if old:
        if old.source_id!=source_id or old.destination_id!=dest.pk or old.product_id!=product.pk or old.quantity_base!=qty or old.created_by_id!=user.pk:
            raise ValidationError('This transfer was already saved. Open a new transfer.')
        return old
    batches=list(StockBatch.objects.select_for_update().filter(product=product,quantity_remaining_base__gt=0).order_by('received_at','pk'))
    on_hand=sum((b.quantity_remaining_base for b in batches),ZERO)
    if qty>on_hand-reserved(product):
        raise ValidationError('Stoo haitoshi baada ya oda zilizotengwa. / Insufficient unreserved stock.')
    record=StockTransfer.objects.create(key=key,source_id=source_id,destination=dest,product=product,
                                        quantity_base=qty,note=note[:180],created_by=user)
    remaining=qty
    reference=f'TRF-{record.pk:06d}'
    for batch in batches:
        take=min(batch.quantity_remaining_base,remaining)
        batch.quantity_remaining_base-=take
        batch.save(update_fields=['quantity_remaining_base'])
        incoming=StockBatch.all_objects.create(branch=dest,product=product,source='TRANSFER',reference=reference,
                      quantity_received_base=take,quantity_remaining_base=take,unit_cost_base=batch.unit_cost_base,created_by=user)
        TransferAllocation.objects.create(transfer=record,source_batch=batch,destination_batch=incoming,
                                          quantity_base=take,unit_cost_base=batch.unit_cost_base)
        remaining-=take
        if not remaining:
            break
    StockAdjustment.all_objects.create(branch_id=source_id,product=product,adjustment_type='decrease',
                                       quantity_base=qty,reason=f'{reference} → {dest.code}',created_by=user)
    StockAdjustment.all_objects.create(branch=dest,product=product,adjustment_type='increase',
                                       quantity_base=qty,reason=f'{reference} ← {record.source.code}',created_by=user)
    return record

@admin_required
def transfers(request):
    from django.db.models import Q
    branch=request.branch
    destinations=Branch.objects.filter(active=True).exclude(pk=branch.pk)
    units=ProductUnit.objects.filter(product__is_active=True,is_active=True).select_related('product')
    stock=dict(StockBatch.objects.values('product_id').annotate(v=Sum('quantity_remaining_base')).values_list('product_id','v'))
    from .models import Line
    holds=dict(Line.objects.filter(order__status__in=['pending','verified']).values('unit__product_id').annotate(v=Sum('base')).values_list('unit__product_id','v'))
    for unit in units:
        unit.available=max(ZERO, (stock.get(unit.product_id) or ZERO)-(holds.get(unit.product_id) or ZERO))
    if request.method=='POST':
        try:
            dest=destinations.get(pk=request.POST.get('destination'))
            record=transfer_stock(request.user,dest,request.POST.get('unit'),request.POST.get('quantity'),request.POST.get('note','').strip(),request.POST.get('transfer_key'))
            messages.success(request,message(request,f'Stoo imehamishwa: TRF-{record.pk:06d}',f'Stock transferred: TRF-{record.pk:06d}'))
            return redirect('branch_transfers')
        except (ValidationError, Problem, ValueError, TypeError, IntegrityError, Branch.DoesNotExist, ProductUnit.DoesNotExist) as exc:
            messages.error(request, str(exc.message) if isinstance(exc,ValidationError) else message(request,'Hakiki tawi, bidhaa na kiasi.','Check the branch, product and quantity.'))
    history=StockTransfer.objects.filter(Q(source=branch)|Q(destination=branch)).select_related('source','destination','product','created_by')[:200]
    return render(request,'branch_transfers.html',dict(destinations=destinations,units=units,history=history,transfer_key=uuid4()))
