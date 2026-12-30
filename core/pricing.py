"""Admin-controlled unit replacement, distribution prices and audited trip amendments."""
from decimal import Decimal
from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction, IntegrityError, OperationalError
from django.db.models import Q
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.core import signing
from .decorators import admin_required
from .models import Product, ProductUnit
from .models import PricingAudit
from .quantities import number, label, total
from .services import money


def ensure_admin(user):
    if not (user.is_authenticated and (user.is_superuser or getattr(getattr(user, 'profile', None), 'role', '') == 'admin')):
        raise PermissionDenied


def decimal_text(value):
    """Exact canonical decimal text for signed review snapshots (no rounding)."""
    value = Decimal(str(value))
    if not value.is_finite():
        raise ValidationError('Invalid numeric value in review snapshot.')
    if value == 0:
        return '0'
    result = format(value, 'f')
    return result.rstrip('0').rstrip('.') if '.' in result else result


def snapshot(unit):
    return dict(id=unit.pk, name=unit.name, symbol=unit.symbol, conversion=decimal_text(unit.conversion_to_base), shop_price=decimal_text(unit.selling_price), active=unit.is_active, default=unit.is_default)


def optional_price(raw):
    return None if raw is None or str(raw).strip() == '' else number(raw)


def audit(user, kind, reason, before, after, **kwargs):
    PricingAudit.objects.create(kind=kind, changed_by=user, reason=reason, old_values=before, new_values=after, **kwargs)


class UnitCorrectionForm(forms.Form):
    name = forms.CharField(max_length=60)
    symbol = forms.CharField(max_length=20)
    conversion_to_base = forms.DecimalField(max_digits=14, decimal_places=3, min_value=Decimal('0.001'))
    selling_price = forms.DecimalField(max_digits=14, decimal_places=2, min_value=0)
    is_default = forms.BooleanField(required=False)
    is_active = forms.BooleanField(required=False)
    reason = forms.CharField(max_length=240)
    confirm = forms.BooleanField(label='I understand that previous quantities and costs will not change.')
    token = forms.CharField(widget=forms.HiddenInput)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        for field in self.fields.values():
            if not isinstance(field.widget,(forms.CheckboxInput,forms.HiddenInput)):
                field.widget.attrs['class']='form-control'


def unit_token(unit):
    return signing.dumps(snapshot(unit), salt='kijo-unit-v11')


def check_token(token, current, salt):
    try:
        previous=signing.loads(token,salt=salt,max_age=7200)
    except signing.BadSignature:
        raise ValidationError('Review expired or invalid. Reload and try again.')
    if previous != current:
        raise ValidationError('The record changed since you opened it. Reload and review again.')


from .branch_context import global_catalog

@global_catalog
def history(unit):
    return unit.saleitem_set.exists() or unit.purchaseitem_set.exists() or unit.line_set.exists()


def normalize_default(product, unit):
    if unit.is_active and unit.is_default:
        product.selling_units.exclude(pk=unit.pk).update(is_default=False)
    elif not product.selling_units.filter(is_active=True,is_default=True).exists():
        first=product.selling_units.filter(is_active=True).order_by('conversion_to_base','pk').first()
        if first: ProductUnit.objects.filter(pk=first.pk).update(is_default=True)


@transaction.atomic
def update_unit(pk, values, user):
    ensure_admin(user)
    product_id=ProductUnit.objects.values_list('product_id',flat=True).get(pk=pk)
    product=Product.objects.select_for_update().get(pk=product_id)
    unit=ProductUnit.objects.select_for_update().get(pk=pk)
    before=snapshot(unit)
    check_token(values['token'],before,'kijo-unit-v11')
    reason=label(values['reason'],240)
    if not values.get('confirm'): raise ValidationError('Confirm the correction first.')
    name=label(values['name'],60); symbol=label(values['symbol'],20)
    conversion=number(values['conversion_to_base'],3,positive=True)
    shop=number(values['selling_price'])
    active=bool(values.get('is_active')); default=bool(values.get('is_default')) and active
    if product.selling_units.exclude(pk=pk).filter(name__iexact=name).exists():
        raise ValidationError('Another selling unit already has that name. Edit that unit or choose a distinct name.')
    structural=(name!=unit.name or symbol!=unit.symbol or conversion!=unit.conversion_to_base)
    replaced=structural and history(unit)
    if replaced:
        # Preserve historical FK and symbol; only rename archived record if necessary for unique name.
        if name.casefold()==unit.name.casefold():
            suffix=f' [old #{unit.pk}]'
            archived=unit.name[:60-len(suffix)]+suffix
            if product.selling_units.exclude(pk=pk).filter(name__iexact=archived).exists():
                raise ValidationError('An archived name already exists. Choose a distinct corrected unit name.')
            unit.name=archived
        unit.is_active=False;unit.is_default=False
        unit.save(update_fields=['name','is_active','is_default'])
        unit=ProductUnit(product=product)
    unit.name=name;unit.symbol=symbol;unit.conversion_to_base=conversion;unit.selling_price=shop;unit.is_active=active;unit.is_default=default
    unit.full_clean();unit.save();normalize_default(product,unit);unit.refresh_from_db()
    audit(user,'unit_replacement' if replaced else 'unit_edit',reason,before,snapshot(unit),product=product)
    return unit,replaced


@admin_required
def unit_edit(request,pk):
    unit=get_object_or_404(ProductUnit.objects.select_related('product'),pk=pk)
    initial=dict(name=unit.name,symbol=unit.symbol,conversion_to_base=unit.conversion_to_base,selling_price=unit.selling_price,is_active=unit.is_active,is_default=unit.is_default,token=unit_token(unit))
    form=UnitCorrectionForm(request.POST if request.method=='POST' else None,initial=initial)
    if request.method=='POST' and form.is_valid():
        try:
            changed,replaced=update_unit(pk,form.cleaned_data,request.user)
            messages.success(request,'Corrected unit created and previous unit archived. Historical stock movements unchanged.' if replaced else 'Selling unit updated.')
            return redirect('product_edit',pk=changed.product_id)
        except ValidationError as exc: form.add_error(None,exc)
        except (IntegrityError,OperationalError): form.add_error(None,'Could not save. Reload and try again.')
    return render(request,'unit_correction.html',dict(unit=unit,form=form,has_history=history(unit),audits=unit.product.pricing_audits.order_by('-pk')[:20]))


@admin_required
@require_POST
@transaction.atomic
def archive_unit(request,pk):
    unit=get_object_or_404(ProductUnit,pk=pk)
    product=Product.objects.select_for_update().get(pk=unit.product_id)
    unit=ProductUnit.objects.select_for_update().get(pk=pk)
    before=snapshot(unit)
    unit.is_active=False;unit.is_default=False;unit.save(update_fields=['is_active','is_default']);normalize_default(product,unit)
    audit(request.user,'unit_archive','Archived selling unit',before,snapshot(unit),product=product)
    messages.success(request,'Unit archived; historical records preserved.')
    return redirect('product_edit',pk=product.pk)


