"""Shared 42-column receipt layout for the local ESC/POS printer."""
import base64
import textwrap
import unicodedata
from decimal import Decimal
from django.utils import timezone
from django.core.exceptions import ObjectDoesNotExist
from .models import ShopSettings

WIDTH = 42


def clean(value):
    # Data may contain customer/product names. Never let embedded controls alter a print job.
    value = ''.join(' ' if unicodedata.category(c).startswith('C') else c for c in str(value or ''))
    return ' '.join(value.encode('cp1252', errors='replace').decode('cp1252').split())


def fmt(value, places=3):
    return f'{value or Decimal(0):,.{places}f}'.rstrip('0').rstrip('.')


def when(value):
    return timezone.localtime(value).strftime('%d/%m/%Y %H:%M')


class Ticket:
    def __init__(self, shop, en, width=WIDTH):
        self.en, self.width, self.lines = en, width, []
        self.center(shop.get('name', 'KIJO FOOD LOVERS').upper())
        if shop.get('address'):
            self.center(shop['address'])
        if shop.get('phone'):
            self.center(f"{self.t('Simu', 'Phone')}: {shop['phone']}")
        if shop.get('tin'):
            self.center(f"TIN: {shop['tin']}")
        if shop.get('branch'):
            self.center(f"{self.t('Tawi', 'Branch')}: {shop['branch']}")
        self.rule()

    def t(self, sw, en):
        return en if self.en else sw

    def center(self, value):
        for line in textwrap.wrap(clean(value), self.width) or ['']:
            self.lines.append(line.center(self.width).rstrip())

    def text(self, value):
        self.lines.extend(textwrap.wrap(clean(value), self.width) or [''])

    def pair(self, left, right):
        left, right = clean(left), clean(right)
        if len(left) + len(right) + 1 <= self.width:
            self.lines.append(left.ljust(self.width-len(right)) + right)
        else:
            self.text(left)
            self.lines.extend(line.rjust(self.width) for line in textwrap.wrap(right, self.width))

    def rule(self):
        self.lines.append('-' * self.width)

    def item(self, name, quantity, price, amount, discount=0):
        self.text(name)
        self.pair(f'{fmt(quantity)} x {fmt(price, 2)}', fmt(amount, 2))
        if discount:
            self.pair('  ' + self.t('Punguzo', 'Discount'), '-' + fmt(discount, 2))

    def finish(self):
        text = '\n'.join(self.lines) + '\n\n'
        return {'text': text, 'base64': base64.b64encode(text.encode('cp1252', errors='replace')).decode('ascii')}


def payment_label(method, en):
    return {'cash': ('Taslimu','Cash'), 'mobile_money': ('Pesa kwa simu','Mobile money'),
            'bank': ('Benki','Bank'), 'debt': ('Mkopo','Credit')}.get(method, (method, method))[bool(en)]


def title(ticket, sale=None, cancelled=False, verified=False):
    if sale and sale.status == 'voided':
        label = ticket.t('MAUZO YAMEFUTWA', 'VOIDED SALE')
    elif sale and sale.payment_method == 'debt':
        label = ticket.t('RISITI YA MKOPO', 'CREDIT SALE RECEIPT')
    elif sale and sale.payment_method == 'cash':
        label = ticket.t('RISITI YA MAUZO TASLIMU', 'CASH SALE RECEIPT')
    elif sale:
        label = ticket.t('RISITI YA MAUZO', 'SALES RECEIPT')
    elif cancelled:
        label = ticket.t('ODA IMEFUTWA', 'CANCELLED ORDER')
    else:
        label = ticket.t('ODA - HAIJALIPWA', 'ORDER - UNPAID')
    ticket.center(label)
    if sale:
        ticket.center(sale.receipt_no)


def summary(ticket, total, item_discount, bill_discount, subtotal):
    ticket.rule()
    if item_discount or bill_discount:
        ticket.pair(ticket.t('Jumla kabla ya punguzo','Subtotal'), fmt(subtotal, 2))
    if item_discount:
        ticket.pair(ticket.t('Punguzo la bidhaa','Item discount'), '-' + fmt(item_discount, 2))
    if bill_discount:
        ticket.pair(ticket.t('Punguzo la oda','Order discount'), '-' + fmt(bill_discount, 2))
    ticket.pair(ticket.t('JUMLA TZS','TOTAL TZS'), fmt(total, 2))
    ticket.rule()


def order_receipt(order, en=False):
    ticket = Ticket(order.shop, en)
    sale = order.sale
    title(ticket, sale, order.status=='cancelled')
    ticket.center(order.number)
    ticket.text(when(sale.sold_at if sale else order.created))
    teller = sale.cashier if sale else order.clerk
    ticket.text(f"{ticket.t('Mhudumu','Clerk')}: {teller.get_full_name() or teller.username}")
    if order.customer:
        ticket.text(f"{ticket.t('Mteja','Customer')}: {order.customer}")
    if order.phone:
        ticket.text(f"{ticket.t('Simu','Phone')}: {order.phone}")
    if not sale and order.status == 'verified':
        ticket.text(ticket.t('Bidhaa zimekaguliwa', 'Goods checked'))
    ticket.rule()
    ticket.pair(ticket.t('KIASI X BEI','QTY X PRICE'), ticket.t('JUMLA','TOTAL'))
    ticket.rule()
    lines = list(order.lines.all())
    for line in lines:
        ticket.item(line.label, line.qty, line.price, line.amount, line.discount)
    discounts = sum(x.discount for x in lines)
    summary(ticket, order.total, discounts, order.bill_discount, sum(x.amount+x.discount for x in lines))
    if sale and sale.status != 'voided':
        ticket.text(f"{ticket.t('Malipo','Payment')}: {payment_label(sale.payment_method, en)}")
        if sale.payment_method == 'cash':
            ticket.pair(ticket.t('Pesa iliyopokelewa','Cash received'), fmt(order.tender, 2))
            ticket.pair(ticket.t('Chenji','Change'), fmt(order.change, 2))
        elif sale.payment_method == 'debt':
            ticket.pair(ticket.t('Deni la oda hii','Credit amount'), fmt(order.total, 2))
        ticket.center(order.shop.get('receipt_footer',''))
    elif not sale and order.status != 'cancelled':
        ticket.center(ticket.t('Hii si risiti ya malipo.', 'Not proof of payment.'))
    return ticket.finish()


def sale_receipt(sale, en=False):
    # Keep the same number, amounts and store snapshot on a reprint from sales history.
    try:
        order = sale.order
    except ObjectDoesNotExist:
        order = None
    if order:
        return order_receipt(order, en)
    shop = ShopSettings.get_solo()
    ticket = Ticket(shop.receipt_snapshot(sale.branch), en)
    title(ticket, sale)
    ticket.text(when(sale.sold_at))
    ticket.text(f"{ticket.t('Mhudumu','Clerk')}: {sale.cashier.get_full_name() or sale.cashier.username}")
    if sale.customer_name:
        ticket.text(f"{ticket.t('Mteja','Customer')}: {sale.customer_name}")
    ticket.rule()
    ticket.pair(ticket.t('KIASI X BEI','QTY X PRICE'), ticket.t('JUMLA','TOTAL'))
    ticket.rule()
    for item in sale.items.all():
        ticket.item(f'{item.product.name} · {item.unit.name}', item.quantity, item.normal_unit_price,
                    item.final_total, item.discount_amount)
    summary(ticket, sale.grand_total, sale.item_discount_total, sale.sale_discount, sale.subtotal)
    if sale.status != 'voided':
        ticket.text(f"{ticket.t('Malipo','Payment')}: {payment_label(sale.payment_method,en)}")
        ticket.center(shop.receipt_footer)
    return ticket.finish()
