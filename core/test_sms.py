from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from datetime import timedelta
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.http import QueryDict
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from .models import SmsSettings, SmsMessage, Branch, Category, Product, ProductUnit, Order, Sale, PersonalReceivable
from .checkout import place, act, order_version, Problem
from .services import add_opening_stock, record_customer_payment, void_sale
from .branch_context import branch_scope
from .sms import normalize_phone, validate_template, process_one, refresh_delivery, queue_sale, balance

@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SmsTests(TestCase):
    def setUp(self):
        self.admin=User.objects.create_user('owner',password='test',is_superuser=True)
        self.client.force_login(self.admin)
        self.prod=Product.objects.create(name='Rice',category=Category.objects.create(name='Food'),base_unit='KG')
        self.unit=ProductUnit.objects.create(product=self.prod,name='Kilo',symbol='kg',conversion_to_base=1,selling_price=3000)
        add_opening_stock(product=self.prod,quantity_base=100,unit_cost_base=1000,reference='',user=self.admin)
        self.phone='0712345678'
    def order(self,method='cash',phone=None):
        o=place(self.admin,uuid4(),'Test Customer',{self.unit.pk:'1'},phone=self.phone if phone is None else phone)
        q=QueryDict(mutable=True);q['action']='verify';q.setlist('line',[str(v) for v in o.lines.values_list('pk',flat=True)])
        act(o.pk,self.admin,q)
        o.refresh_from_db()
        return o
    def pay(self,method='cash',phone=None):
        o=self.order(method,phone)
        act(o.pk,self.admin,dict(action='pay',method=method,tender='5000',version=order_version(o)))
        o.refresh_from_db()
        return o
    def test_sms_after_payment_only(self):
        o=self.order()
        self.assertEqual(SmsMessage.objects.count(),0)
        act(o.pk,self.admin,dict(action='pay',method='cash',tender='5000',version=order_version(o)))
        o.refresh_from_db()
        msg=SmsMessage.objects.get()
        self.assertEqual(msg.status,'simulated')
        self.assertEqual(msg.sender,'KIJO FOOD')
        self.assertEqual(msg.phone,'255712345678')
        self.assertIn('3,000',msg.body)
        self.assertNotIn('5,000',msg.body)
        queue_sale(o.sale,self.phone)
        self.assertEqual(SmsMessage.objects.count(),1)
    def test_three_payment_methods(self):
        for method,word in [('cash','taslimu'),('mobile_money','pesa kwa simu'),('bank','benki')]:
            o=self.pay(method)
            self.assertIn(word,SmsMessage.objects.get(source_id=o.sale_id,event='sale').body)
    def test_credit_and_repayment(self):
        o=self.pay('debt')
        credit=SmsMessage.objects.get(event='credit')
        self.assertIn('3,000',credit.body)
        payment=record_customer_payment(customer=o.sale.customer,amount=1000,method='mobile_money',reference='',notes='',user=self.admin)
        msg=SmsMessage.objects.get(event='repayment')
        self.assertIn('1,000',msg.body);self.assertIn('2,000',msg.body)
        self.assertEqual(msg.status,'simulated')
    def test_manual_receivable(self):
        r=self.client.post('/ninaowadai/',{'name':'A','phone':self.phone,'amount_owed':'5000'})
        self.assertEqual(r.status_code,302)
        row=PersonalReceivable.objects.get()
        self.assertEqual(SmsMessage.objects.get(event='manual_credit').status,'simulated')
        r=self.client.post(f'/ninaowadai/{row.pk}/payments/add/',{'amount':'2000','method':'cash'})
        self.assertEqual(r.status_code,302)
        self.assertIn('3,000',SmsMessage.objects.get(event='manual_repayment').body)
    def test_invalid_and_opt_out(self):
        self.pay(phone='abc')
        self.assertEqual(SmsMessage.objects.get().status,'skipped')
        conf=SmsSettings.get_solo();conf.blocked_numbers='255712345678';conf.save()
        o=self.pay()
        self.assertEqual(SmsMessage.objects.get(source_id=o.sale_id).status,'skipped')
        self.assertEqual(normalize_phone('+255 712 345 678'),'255712345678')
        self.assertFalse(normalize_phone('07123abc45678'))
        with self.assertRaises(ValidationError):validate_template('{name.__class__}')
    def test_rollback_does_not_send(self):
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.pay()
                raise RuntimeError('rollback')
        self.assertFalse(SmsMessage.objects.exists())
        self.assertFalse(Sale.objects.exists())
    def test_ui_permissions_and_branch_scope(self):
        self.pay()
        for lang in ('sw','en'):
            self.client.post('/language/',{'lang':lang})
            for url in ('/sms/','/sms/settings/'):
                self.assertContains(self.client.get(url),'KIJO FOOD')
        branch=Branch.objects.create(name='B',code='B')
        manager=User.objects.create_user('m',password='test')
        manager.profile.role='manager';manager.profile.branch=branch;manager.profile.save()
        self.client.force_login(manager)
        self.assertEqual(self.client.get('/sms/').context['total'],0)
        self.assertEqual(self.client.get('/sms/settings/').status_code,302)
        self.assertEqual(self.client.get('/sms/balance/').status_code,302)
    def test_manual_test_idempotent(self):
        key=str(uuid4())
        payload={'phone':self.phone,'body':'Asante','key':key,'confirm':'yes'}
        for _ in range(2):self.client.post('/sms/send/',payload)
        self.assertEqual(SmsMessage.objects.count(),1)
        self.assertEqual(SmsMessage.objects.get().status,'simulated')
    @override_settings(KIJO_BEEM_API_KEY='fake',KIJO_BEEM_SECRET_KEY='fake',KIJO_SMS_LIVE_ENABLED=True,KIJO_SMS_AUTOMATION_ENABLED=True)
    @patch('core.sms.provider_request')
    def test_provider_lifecycle_and_retry_safety(self,api):
        conf=SmsSettings.get_solo();conf.mode='live';conf.save()
        self.pay()
        self.assertEqual(SmsMessage.objects.get().status,'queued')
        api.assert_not_called()
        api.return_value=(200,{'successful':True,'code':100,'valid':1,'request_id':123})
        self.assertTrue(process_one())
        self.assertFalse(process_one())
        msg=SmsMessage.objects.get()
        self.assertEqual(msg.status,'accepted')
        self.assertEqual(api.call_args.args[1]['source_addr'],'KIJO FOOD')
        self.assertEqual(api.call_args.args[1]['recipients'][0]['dest_addr'],'255712345678')
        msg.accepted_at=timezone.now()-timedelta(minutes=6);msg.save(update_fields=['accepted_at'])
        api.return_value=(200,[{'dest_addr':msg.phone,'request_id':'123','status':'DELIVERED'}])
        self.assertTrue(refresh_delivery(msg))
        msg.refresh_from_db();self.assertEqual(msg.status,'delivered')
        self.pay()
        api.return_value=(0,{})
        self.assertTrue(process_one())
        self.assertEqual(SmsMessage.objects.filter(status='unknown').count(),1)
        self.assertFalse(process_one())
        api.return_value=(200,{'data':{'credit_balance':123}})
        self.assertEqual(balance(),Decimal('123'))
    @override_settings(KIJO_BEEM_API_KEY='fake',KIJO_BEEM_SECRET_KEY='fake',KIJO_SMS_LIVE_ENABLED=True,KIJO_SMS_AUTOMATION_ENABLED=True)
    @patch('core.sms.provider_request')
    def test_void_before_send_and_explicit_rejection(self,api):
        conf=SmsSettings.get_solo();conf.mode='live';conf.save()
        o=self.pay();void_sale(sale=o.sale,user=self.admin,reason='test')
        self.assertTrue(process_one())
        self.assertEqual(SmsMessage.objects.get().status,'skipped')
        api.assert_not_called()
        self.pay()
        api.return_value=(400,{'code':102})
        self.assertTrue(process_one())
        self.assertEqual(SmsMessage.objects.filter(status='failed').count(),1)
    @override_settings(KIJO_DEMO=True,KIJO_BEEM_API_KEY='fake',KIJO_BEEM_SECRET_KEY='fake',KIJO_SMS_LIVE_ENABLED=True,KIJO_SMS_AUTOMATION_ENABLED=True)
    @patch('core.sms.provider_request')
    def test_demo_never_live(self,api):
        conf=SmsSettings.get_solo();conf.mode='live';conf.save()
        self.pay()
        self.assertEqual(SmsMessage.objects.get().status,'simulated')
        self.assertFalse(process_one())
        api.assert_not_called()
