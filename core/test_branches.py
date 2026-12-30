from decimal import Decimal
from uuid import uuid4
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from .branch_context import branch_scope
from .branches import transfer_stock
from .checkout import place, act, order_version, reserved
from .models import (Branch, Product, ProductUnit, Category, Order, Sale, StockBatch,
                     Expense, Customer, CustomerPayment, Purchase, Stocktake, PersonalReceivable,
                     StockTransfer, TransferAllocation, ShopSettings, CashClosing)
from .services import add_opening_stock, record_customer_payment, close_cash_day
from .receipt_print import order_receipt

@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class BranchWorkflow(TestCase):
    def setUp(self):
        self.main=Branch.objects.get(pk=1)
        self.other=Branch.objects.create(name='Tawi B',code='B',address='Soko B',phone='0000000000')
        self.admin=User.objects.create_user('owner',password='test123456',is_superuser=True)
        self.cashier=User.objects.create_user('cashier',password='test123456')
        self.cashier.profile.branch=self.other
        self.cashier.profile.save()
        self.p=Product.objects.create(name='Mchele',category=Category.objects.create(name='Nafaka'),base_unit='KG')
        self.u=ProductUnit.objects.create(product=self.p,name='Kilo',symbol='kg',conversion_to_base=1,selling_price=3000)
        for qty,cost in [(3,1000),(7,2000)]:
            add_opening_stock(product=self.p,quantity_base=qty,unit_cost_base=cost,reference='test',user=self.admin)
        with branch_scope(self.other.pk):
            add_opening_stock(product=self.p,quantity_base=40,unit_cost_base=2500,reference='other',user=self.admin)
        self.client.force_login(self.admin)
    def post(self,url,data,branch=1):
        return self.client.post(url,dict(data,branch_context=branch))
    def switch(self):
        self.assertEqual(self.client.post('/branches/switch/',{'branch':self.other.pk}).status_code,302)
    def place_pay(self,name=''):
        o=place(self.admin,uuid4(),name,{self.u.pk:'1'})
        # act expects QueryDict.getlist
        from django.http import QueryDict
        q=QueryDict(mutable=True);q['action']='verify';q.setlist('line',[str(x) for x in o.lines.values_list('pk',flat=True)])
        act(o.pk,self.admin,q)
        o.refresh_from_db()
        self.assertEqual(o.status,'verified')
        act(o.pk,self.admin,dict(action='pay',method='debt' if name else 'cash',tender='3000',version=order_version(o)))
        o.refresh_from_db()
        return o
    def test_scope_and_receipts(self):
        a=self.place_pay()
        with branch_scope(self.other.pk):
            b=self.place_pay()
            self.assertEqual(self.p.stock_qty,39)
            self.assertEqual(Sale.objects.count(),1)
            self.assertEqual(Order.objects.count(),1)
            self.assertIn('Soko B',order_receipt(b)['text'])
            self.assertIn('Tawi B',order_receipt(b)['text'])
        self.assertEqual(self.p.stock_qty,9)
        self.assertEqual(Sale.objects.count(),1)
        self.assertEqual(Sale.all_objects.count(),2)
        self.assertEqual(self.client.get(f'/order/{b.pk}/').status_code,404)
        self.switch()
        self.assertEqual(self.client.get(f'/order/{a.pk}/').status_code,404)
        self.assertContains(self.client.get(f'/order/{b.pk}/'),'Tawi B')
        self.assertEqual(self.client.get(f'/sales/{a.sale_id}/').status_code,404)
        self.assertEqual(self.post(f'/order/{a.pk}/',dict(action='cancel'),self.other.pk).status_code,404)
    def test_cashier_assignment_and_stale_posts(self):
        self.client.force_login(self.cashier)
        self.assertEqual(self.client.get('/pos/').context['active_branch'].pk,self.other.pk)
        self.client.post('/branches/switch/',{'branch':1})
        self.assertEqual(self.client.get('/pos/').context['active_branch'].pk,self.other.pk)
        self.assertEqual(self.client.get('/branches/').status_code,302)
        self.assertEqual(self.post('/pos/checkout/',{},1).status_code,409)
        self.assertEqual(self.client.post('/pos/checkout/',{}).status_code,409)
    def test_stock_transfer_fifo_and_reservations(self):
        order=place(self.admin,uuid4(),'',{self.u.pk:'6'})
        with self.assertRaises(ValidationError):
            transfer_stock(self.admin,self.other,self.u.pk,'5')
        self.assertEqual(self.p.stock_qty,10)
        t=transfer_stock(self.admin,self.other,self.u.pk,'4')
        self.assertEqual(t.quantity_base,4)
        self.assertEqual(self.p.stock_qty,6)
        self.assertEqual(reserved(self.p),6)
        self.assertEqual(list(t.allocations.order_by('pk').values_list('quantity_base','unit_cost_base')),[(Decimal('3'),Decimal('1000')),(Decimal('1'),Decimal('2000'))])
        with branch_scope(self.other.pk):
            self.assertEqual(self.p.stock_qty,44)
            self.assertEqual(StockBatch.objects.filter(source='TRANSFER').count(),2)
            self.assertEqual(reserved(self.p),0)
    def test_branch_pages_both_languages(self):
        for lang in ('sw','en'):
            self.client.post('/language/',{'lang':lang})
            for path in ['/branches/','/branches/add/','/branches/1/edit/','/branches/transfers/','/users/add/','/stock/','/stock/quick-correction/','/stock/print-count/','/pos/','/reports/','/end-day/']:
                self.assertEqual(self.client.get(path).status_code,200,path)
    def test_branch_creation_and_user_assignment(self):
        r=self.post('/branches/add/',dict(name='Tawi C',code='c',address='Eneo C',phone=''))
        self.assertEqual(r.status_code,302)
        c=Branch.objects.get(code='C')
        r=self.post('/users/add/',dict(username='newstaff',first_name='New',last_name='',password='test-12345',role='cashier',is_active='on',branch=c.pk))
        self.assertEqual(r.status_code,302)
        self.assertEqual(User.objects.get(username='newstaff').profile.branch_id,c.pk)
    def test_credit_isolation(self):
        a=self.place_pay('Same name')
        with branch_scope(self.other.pk):
            b=self.place_pay('Same name')
            self.assertEqual(Customer.objects.count(),1)
            self.assertNotEqual(a.sale.customer_id,b.sale.customer_id)
        self.assertEqual(Customer.objects.count(),1)
        self.assertEqual(Customer.all_objects.count(),2)
        self.switch()
        self.assertEqual(self.client.get(f'/debts/customers/{a.sale.customer_id}/').status_code,404)
    def test_branch_transfer_web_and_report(self):
        r=self.post('/branches/transfers/',dict(destination=self.other.pk,unit=self.u.pk,quantity='1',note='test'))
        self.assertEqual(r.status_code,302)
        self.assertEqual(StockTransfer.objects.count(),1)
        a=self.place_pay()
        self.assertEqual(self.client.get('/branches/').context['totals']['sales'],3000)
        self.switch()
        self.assertEqual(self.client.get('/reports/').context['revenue'],0)
    def test_settings_update_open_orders_across_branches(self):
        a=place(self.admin,uuid4(),'',{self.u.pk:'1'})
        with branch_scope(self.other.pk):
            b=place(self.admin,uuid4(),'',{self.u.pk:'1'})
        r=self.post('/settings/',{'name':'KIJO TEST','address':'HQ','phone':'000','tin':'123','domain':'kijofoodlovers.store','receipt_footer':'Asante','currency':'TZS','low_stock_default':'5'})
        self.assertEqual(r.status_code,302)
        a.refresh_from_db()
        with branch_scope(self.other.pk):
            b.refresh_from_db()
            self.assertEqual(b.shop['name'],'KIJO TEST')
            self.assertEqual(b.shop['address'],'Soko B')
        self.assertEqual(a.shop['address'],'HQ')
    def test_closed_stock_sheet_and_quick_stock_scope(self):
        response=self.client.get('/stock/print-count/')
        self.assertEqual(response.context['rows'][0]['expected'],'10')
        self.switch()
        response=self.client.get('/stock/print-count/')
        self.assertEqual(response.context['rows'][0]['expected'],'40')

    def test_transfer_duplicate_key(self):
        key=uuid4()
        a=transfer_stock(self.admin,self.other,self.u.pk,'2',key=key)
        b=transfer_stock(self.admin,self.other,self.u.pk,'2',key=key)
        self.assertEqual(a.pk,b.pk)
        self.assertEqual(self.p.stock_qty,8)
        self.assertEqual(StockTransfer.objects.count(),1)
