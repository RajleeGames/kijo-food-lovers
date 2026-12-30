import csv
from datetime import date
from decimal import Decimal, ROUND_DOWN
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from functools import wraps
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError
from django.db.models import Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from .decorators import admin_required, manager_required
from .templatetags.guta_numbers import compact
from .models import Product, ProductUnit, StockBatch, Sale, Expense, SaleItem
from . import cost_review
def _error(request, exc):
    if isinstance(exc, ValidationError):
        messages.error(request, ' '.join(exc.messages))
    else:
        messages.error(request, 'Unable to save. The record may have changed or the database is busy. Reload and try again.')


@manager_required
def stock_detail(request, pk):
    product=get_object_or_404(Product.objects.select_related('category'),pk=pk)
    batches=list(product.batches.select_related('purchase_item__unit','purchase_item__purchase','created_by').prefetch_related('sale_allocations').order_by('-received_at','-id'))
    for batch in batches:
        batch.can_edit_cost=True
        batch.remaining_value=batch.quantity_remaining_base*batch.unit_cost_base
        batch.used_quantity=batch.quantity_received_base-batch.quantity_remaining_base
        batch.buying_price=batch.purchase_item.cost_per_unit if batch.purchase_item_id else batch.unit_cost_base
        batch.buying_unit=batch.purchase_item.unit.symbol if batch.purchase_item_id else product.base_unit
    qty=sum((b.quantity_remaining_base for b in batches),Decimal('0'))
    value=sum((b.remaining_value for b in batches),Decimal('0'))
    from .checkout import reserved
    on_guta=reserved(product)
    for u in (units := list(product.selling_units.all())):
        u.estimated_cost = (value/qty if qty else (batches[0].unit_cost_base if batches else Decimal('0'))) * u.conversion_to_base
        u.estimated_margin = u.selling_price - u.estimated_cost
    loss_items=SaleItem.objects.filter(product=product, sale__status='completed', profit_before_sale_discount__lt=0).select_related('sale','unit').prefetch_related('allocations__batch').order_by('-sale__sold_at')[:30]
    return render(request,'stock_detail.html',dict(loss_items=loss_items,product=product,batches=batches,units=units,current_qty=qty,current_value=value,average_buying_cost=value/qty if qty else 0,on_guta=on_guta,corrections=product.batches.filter(buying_price_corrections__isnull=False).distinct()))


@admin_required
def stock_batch_cost_edit(request, pk):
    batch=get_object_or_404(StockBatch.objects.select_related('product','purchase_item__unit'),pk=pk)
    current_cost=batch.purchase_item.cost_per_unit if batch.purchase_item_id else batch.unit_cost_base
    cost_unit=batch.purchase_item.unit.symbol if batch.purchase_item_id else batch.product.base_unit
    plan=None
    raw=request.POST.get('cost_per_unit','') if request.method=='POST' else current_cost
    reason=request.POST.get('reason','')
    if request.method=='POST':
        try:
            if request.POST.get('action')=='apply':
                if request.POST.get('confirm')!='yes':
                    raise ValidationError('Confirm that the historical cost and profit changes are correct.')
                cost_review.apply_correction(pk,raw,reason,request.POST.get('digest'),request.user)
                messages.success(request,'Buying price corrected. Affected FIFO costs and profits were recalculated. Stock quantities, sales amounts and cash are unchanged.')
                return redirect('stock_detail',pk=batch.product_id)
            if not reason.strip() or len(reason.strip())>240:
                raise ValidationError('Enter the reason for correction (maximum 240 characters).')
            plan=cost_review.preview(batch,raw,request.user)
        except (ValidationError,IntegrityError,OperationalError) as exc:
            _error(request,exc)
    return render(request,'stock_cost_edit.html',dict(batch=batch,product=batch.product,current_cost=current_cost,cost_unit=cost_unit,raw=raw,reason=reason,plan=plan))

@admin_required
def cost_review_list(request):
    status=request.GET.get('status','completed')
    if status not in ('completed','voided','all'):
        status='completed'
    q=request.GET.get('q','').strip()[:120]
    from django.db.models import Q
    items=SaleItem.objects.filter(profit_before_sale_discount__lt=0).select_related('sale','product','unit').prefetch_related('allocations__batch').order_by('-sale__sold_at','-pk')
    if status!='all':
        items=items.filter(sale__status=status)
    if q:
        items=items.filter(Q(product__name__icontains=q)|Q(sale__receipt_no__icontains=q))
    return render(request,'cost_review_list.html',{'items':items[:100],'q':q,'status':status})
