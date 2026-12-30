from decimal import Decimal, InvalidOperation
from hashlib import sha256
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum
from .models import Order, Line, Product, ProductUnit, ShopSettings
from .services import money, create_sale


class Problem(Exception):
    pass


def check(ok, sw="Hakiki taarifa ulizoingiza.", en="Check the values you entered."):
    if not ok:
        raise Problem(sw, en)


def number(raw, places=3, zero=False):
    try:
        check(
            isinstance(raw, str)
            and len(raw) <= 25
            and raw.replace(".", "", 1).isdecimal()
        )
        val = Decimal(raw)
        check(
            val.is_finite()
            and 0 <= val < 10**10
            and (zero or val > 0)
            and val.as_tuple().exponent >= -places
        )
        return val
    except (InvalidOperation, TypeError, ValueError):
        raise Problem("Weka namba sahihi.", "Enter a valid number.")


def reserved(p):
    return Line.objects.filter(
        unit__product=p, order__status__in=["pending", "verified"]
    ).aggregate(v=Sum("base"))["v"] or Decimal(0)


def convert(unit, q):
    b = q * unit.conversion_to_base
    check(
        b < 10**11
        and b == b.quantize(Decimal(".001"))
        and (unit.product.base_unit in ("KG", "G", "L", "ML") or b == int(b)),
        "Kiasi hakilingani na kipimo.",
        "Quantity does not match the stock unit.",
    )
    return b


@transaction.atomic
def place(user, key, customer, rows, discounts=None, bill="0", phone=""):
    old = Order.objects.filter(key=key).first()
    if old:
        return old
    check(0 < len(rows) <= 200 and len(customer) <= 120)
    shop = ShopSettings.get_solo()
    order = Order.objects.create(
        key=key,
        clerk=user,
        bill_discount=number(bill,2,True),phone=phone[:50],
        customer=customer,
        shop=shop.receipt_snapshot(),
    )
    units = ProductUnit.objects.select_related("product").filter(
        pk__in=rows, is_active=True, product__is_active=True
    )
    units = list(units)
    check(len(units) == len(rows))
    products = {
        p.id: p
        for p in Product.objects.select_for_update()
        .filter(pk__in=[u.product_id for u in units])
        .order_by("id")
    }
    free = {k: p.stock_qty - reserved(p) for k, p in products.items()}
    for u in units:
        qty = number(rows[u.pk])
        base = convert(u, qty)
        free[u.product_id] -= base
        check(
            free[u.product_id] >= 0,
            f"Stoo ya {u.product.name} haitoshi.",
            f"Insufficient available stock for {u.product.name}. Check reservations.",
        )
        discount=number((discounts or {}).get(u.pk,"0"),2,True)
        amount = money(qty * u.selling_price)-discount
        check(0 < amount < 10**12)
        Line.objects.create(
            order=order,
            unit=u,
            label=f"{u.product.name} · {u.name}",
            qty=qty,
            base=base,
            price=u.selling_price,
            discount=discount,
            amount=amount,
        )
    check(0 < order.total < 10**12)
    return order


def order_version(order):
    """Reject repeated/stale additions (including when another clerk verified)."""
    ids = ','.join(str(x.pk) for x in sorted(order.lines.all(), key=lambda x: x.pk))
    return sha256(f'{order.pk}:{order.status}:{ids}'.encode()).hexdigest()


def append_item(order, data):
    check(order.status in ('pending', 'verified'), 'Oda hii imefungwa.', 'This order is closed.')
    check(data.get('version') == order_version(order),
          'Oda imebadilika. Angalia tena kabla ya kuongeza bidhaa.',
          'The order changed. Review it before adding another item.')
    check(order.lines.count() < 200, 'Oda ina bidhaa nyingi sana.', 'This order has too many lines.')
    raw_id = data.get('unit_id', '')
    check(isinstance(raw_id, str) and raw_id.isascii() and raw_id.isdecimal() and len(raw_id) <= 15,
          'Chagua bidhaa.', 'Select a product.')
    unit = ProductUnit.objects.select_related('product').filter(
        pk=int(raw_id), is_active=True, product__is_active=True).first()
    check(unit is not None, 'Bidhaa haipatikani.', 'Product is not available.')
    product = Product.objects.select_for_update().get(pk=unit.product_id)
    qty = number(data.get('quantity', ''))
    base = convert(unit, qty)
    check(product.stock_qty - reserved(product) >= base,
          f'Stoo ya {product.name} haitoshi.', f'Not enough available stock for {product.name}.')
    amount = money(qty * unit.selling_price)
    check(0 < amount < 10**12 and order.total + amount < 10**12,
          'Angalia bei na kiasi.', 'Check the price and quantity.')
    Line.objects.create(order=order, unit=unit, label=f'{product.name} · {unit.name}',
                        qty=qty, base=base, price=unit.selling_price, amount=amount)
    # The newly printed order is the same number. All items must be checked again.
    order.status = 'pending'
    order.verified_at = None
    order.verified_by = None


@transaction.atomic
def act(pk, user, data):
    o = Order.objects.select_for_update().get(pk=pk)
    op = data.get("action")
    if op == "add":
        append_item(o, data)
    elif op == "cancel" and o.status in ("pending", "verified"):
        check(data.get("returned") == "yes")
        o.cancelled_by = user
        o.cancelled_at = timezone.now()
        o.status = "cancelled"
    elif op == "verify" and o.status == "pending":
        check(
            set(data.getlist("line")) == {str(i.pk) for i in o.lines.all()},
            "Kagua bidhaa zote.",
            "Check every item.",
        )
        o.verified_by = user
        o.verified_at = timezone.now()
        o.status = "verified"
    elif op == "pay" and o.status == "verified":
        check(data.get('version') == order_version(o),
              'Oda imebadilika. Angalia jumla kabla ya kulipa.', 'Order changed. Review the total before payment.')
        method = data.get("method")
        check(method in ("cash", "mobile_money", "bank", "debt"))
        name = data.get('customer_name', o.customer).strip()
        phone = data.get('customer_phone', o.phone).strip()
        check(len(name) <= 120 and len(phone) <= 50, 'Angalia jina au simu.', 'Check customer name or phone.')
        if method == 'debt':
            check(bool(name), 'Andika jina la mteja wa mkopo.', 'Enter the credit customer’s name.')
        o.customer = name
        o.phone = phone 
        o.tender = number(data.get("tender"), 2) if method == "cash" else o.total
        check(o.tender >= o.total, "Pesa haitoshi.", "Amount received is too low.")
        cart = []
        for x in o.lines.select_related("unit").order_by("unit__product_id"):
            check(x.qty * x.unit.conversion_to_base == x.base)
            cart.append(
                dict(
                    product_id=x.unit.product_id,
                    unit_id=x.unit_id,
                    quantity=x.qty,
                    price=x.price,
                    discount=x.discount,
                )
            )
        o.sale = create_sale(
            cart=cart,
            payment_method=method,
            customer_name=o.customer,
            sale_discount=o.bill_discount,customer_phone=o.phone,
            cashier=user,
        )
        check(o.sale.grand_total == o.total)
        o.status = "credit" if method=="debt" else "paid"
    else:
        raise Problem(
            "Oda imebadilika. Fungua tena.",
            "Action unavailable. Refresh the page.",
        )
    o.save()
    return o
