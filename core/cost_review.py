"""Admin-only FIFO price restatement, with explicit preview and audit."""
import hashlib
import json
from decimal import Decimal
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from .models import StockBatch, Product, Sale, SaleItem, SaleAllocation
from .models import BuyingPriceCorrection
from .quantities import number, label
from .services import money

ZERO = Decimal('0')

def _admin(user):
    if not (user.is_superuser or getattr(getattr(user,'profile',None),'role','') == 'admin'):
        raise PermissionDenied

def _sum(values):
    return sum(values, ZERO)

def _signed_amount(v):
    number(abs(v))
    return v

def _plan(batch, raw):
    if batch.transferred_out.exists() or hasattr(batch, 'transferred_in'):
        raise ValidationError('This batch is linked to a branch transfer. Correcting its cost requires a linked transfer review.')
    if batch.purchase_item_id:
        p = batch.purchase_item
        if p.base_quantity <= 0 or p.quantity <= 0:
            raise ValidationError('Invalid original purchase conversion. Contact support; do not correct this as a price error.')
        price = number(raw).quantize(Decimal("0.01"))
        purchase_total = number(money(p.quantity * price))
        cost = number((purchase_total / p.base_quantity).quantize(Decimal('0.000001')),6,18)
    else:
        price = cost = number(raw,6,18).quantize(Decimal("0.000001"))
        purchase_total = None
    if cost == batch.unit_cost_base and (not batch.purchase_item_id or price == batch.purchase_item.cost_per_unit):
        raise ValidationError('The buying price has not changed.')
    # Preserve historical conversions and quantities; never use today's selling unit conversion.
    sale_allocs = list(SaleAllocation.objects.filter(batch=batch).order_by('pk'))
    sale_items = list(SaleItem.objects.filter(pk__in={a.sale_item_id for a in sale_allocs}).order_by('pk'))
    item_costs = {}
    for item in sale_items:
        allocs = list(item.allocations.all())
        if _sum(a.quantity_base for a in allocs) != item.base_quantity:
            raise ValidationError(f'Sale item #{item.pk} has inconsistent FIFO quantities. Contact support.')
        item_costs[item.pk] = number(_sum(money(a.quantity_base*cost) if a.batch_id==batch.pk else a.cost_total for a in allocs))
        _signed_amount(item.final_total-item_costs[item.pk])
    sales = list(Sale.objects.filter(pk__in={i.sale_id for i in sale_items}).order_by('pk'))
    sale_rows = []
    for sale in sales:
        new = number(_sum(item_costs.get(i.pk,i.cost_total) for i in sale.items.all()))
        profit = _signed_amount(sale.grand_total-new)
        sale_rows.append(dict(id=sale.pk,reference=sale.receipt_no,status=sale.status,old_cost=sale.cogs_total,new_cost=new,old_profit=sale.profit_total,new_profit=profit))
    audit = dict(batch=batch.pk,old_cost=batch.unit_cost_base,new_cost=cost,price=price,purchase_total=purchase_total,old_stock_value=money(batch.quantity_remaining_base*batch.unit_cost_base),new_stock_value=money(batch.quantity_remaining_base*cost),sales=sale_rows,sale_allocations=[(a.pk,a.quantity_base,a.unit_cost_base,a.cost_total) for a in sale_allocs])
    digest=hashlib.sha256(json.dumps(audit,default=str,sort_keys=True).encode()).hexdigest()
    return dict(audit=audit,digest=digest,price=price,cost=cost,purchase_total=purchase_total,sale_allocs=sale_allocs,sale_items=sale_items,item_costs=item_costs,sale_rows=sale_rows)

def preview(batch,raw,user):
    _admin(user)
    return _plan(batch,raw)

@transaction.atomic
def apply_correction(batch_id,raw,reason,digest,user):
    _admin(user)
    reason=label(reason,240)
    product_id=StockBatch.objects.values_list('product_id',flat=True).get(pk=batch_id)
    Product.objects.select_for_update().get(pk=product_id)
    batch=StockBatch.objects.select_for_update().get(pk=batch_id)
    # Lock affected sales and trips so status and totals cannot change during review/application.
    list(Sale.objects.select_for_update().filter(pk__in=SaleAllocation.objects.filter(batch=batch).values('sale_item__sale_id')).order_by('pk'))
    plan=_plan(batch,raw)
    if not digest or digest != plan['digest']:
        raise ValidationError('The stock or sales changed since your preview. Preview the correction again.')
    old=batch.unit_cost_base
    if batch.purchase_item_id:
        p=batch.purchase_item
        p.cost_per_unit,p.total_cost,p.unit_cost_base=plan['price'],plan['purchase_total'],plan['cost']
        p.save(update_fields=['cost_per_unit','total_cost','unit_cost_base'])
    batch.unit_cost_base=plan['cost'];batch.save(update_fields=['unit_cost_base'])
    for a in plan['sale_allocs']:
        a.unit_cost_base=plan['cost'];a.cost_total=money(a.quantity_base*plan['cost']);a.save(update_fields=['unit_cost_base','cost_total'])
    for i in plan['sale_items']:
        i.cost_total=plan['item_costs'][i.pk];i.profit_before_sale_discount=i.final_total-i.cost_total;i.save(update_fields=['cost_total','profit_before_sale_discount'])
    for r in plan['sale_rows']:
        Sale.objects.filter(pk=r['id']).update(cogs_total=r['new_cost'],profit_total=r['new_profit'])
    BuyingPriceCorrection.objects.create(batch=batch,old_cost_base=old,new_cost_base=plan['cost'],reason=reason,changed_by=user,impact=json.loads(json.dumps(plan['audit'],default=str)))
    return batch
