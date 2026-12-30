from django.test import TestCase
from django.contrib.auth.models import User
from uuid import uuid4
from .checkout import *
from .models import Sale, Category
from .services import add_opening_stock


class Workflow(TestCase):
    def setUp(self):
        self.user = User.objects.create(username="a", is_superuser=True)
        self.client.force_login(self.user)
        self.p = Product.objects.create(
            name="Mchele",
            base_unit="KG",
            category=Category.objects.create(name="Nafaka"),
        )
        self.u = ProductUnit.objects.create(
            name="KG",
            product=self.p,
            symbol="KG",
            selling_price=3000,
            conversion_to_base=1,
        )
        self.b = ProductUnit.objects.create(
            name="Mfuko",
            product=self.p,
            symbol="bag",
            selling_price=135000,
            conversion_to_base=50,
        )
        for qty, cost in [(1, 1500), (99, 2000)]:
            add_opening_stock(
                product=self.p,
                quantity_base=qty,
                unit_cost_base=cost,
                reference="",
                user=self.user,
            )
        self.key = uuid4()
        self.o = place(self.user, self.key, "", {self.u.pk: "0.75", self.b.pk: "1"})
        self.url = f"/order/{self.o.pk}/"

    def verify(self):
        self.client.post(
            self.url,
            {
                "action": "verify",
                "line": list(self.o.lines.values_list("pk", flat=True)),
            },
        )
        self.o.refresh_from_db()
        self.assertEqual(self.o.status, "verified")

    def pay(self, amt="140000"):
        self.client.post(self.url, dict(action="pay", method="cash", tender=amt,version=order_version(Order.objects.get(pk=self.o.pk))))

    def test_pages(self):
        for lang in ["sw", "en"]:
            self.client.post("/language/", dict(lang=lang))
            for path in [
                "/",
                "/stock/",
                "/orders/",
                "/pos/", "/products/", "/stock/quick-correction/", "/products/add/", "/users/add/", "/purchases/", "/purchases/add/", "/debts/", "/ninaowadai/", "/sales/", "/reports/", "/stocktakes/", "/end-day/", "/data-tools/", "/stock/print-count/", "/stock/cost-review/", "/stock/product/1/", "/products/1/edit/", "/products/1/base-unit/", "/stock/batch/1/cost/", "/units/1/update/",
                "/expenses/",
                "/settings/",
                "/users/",
                self.url,
            ]:
                self.assertEqual(self.client.get(path).status_code, 200)

    def test_fifo(self):
        self.verify()
        self.assertFalse(Sale.objects.exists())
        ProductUnit.objects.update(selling_price=100)
        ShopSettings.objects.update(name="New Store")
        self.pay()
        self.pay()
        sale = Sale.objects.get()
        self.assertEqual(sale.grand_total, 137250)
        self.assertEqual(sale.cogs_total, 101000)
        self.assertEqual(self.p.stock_qty, Decimal("49.25"))
        self.assertEqual(reserved(self.p), 0)
        self.assertContains(self.client.get(self.url), "KIJO FOOD LOVERS")
        self.assertContains(self.client.get(self.url), "2,750")

    def test_guard(self):
        self.client.post(
            self.url, {"action": "verify", "line": [self.o.lines.first().id]}
        )
        self.pay()
        self.assertFalse(Sale.objects.exists())
        self.verify()
        self.pay("100")
        self.assertFalse(Sale.objects.exists())

    def test_reserved(self):
        self.assertEqual(place(self.user, self.key, "", {self.u.pk: "1"}), self.o)
        self.assertEqual(reserved(self.p), Decimal("50.75"))
        with self.assertRaises(Problem):
            place(self.user, uuid4(), "", {self.b.pk: "1"})
        self.assertEqual(Order.objects.count(), 1)
        self.client.post(
            "/stock/adjust/", dict(adjustment_type="decrease", product=self.p.id, quantity="90", reason="count")
        )
        self.assertEqual(self.p.stock_qty, 100)

    def test_release(self):
        self.verify()
        self.client.post(self.url, dict(action="cancel", returned="yes"))
        self.pay()
        self.assertEqual(reserved(self.p), 0)
        self.assertEqual(self.p.stock_qty, 100)
        self.assertFalse(Sale.objects.exists())

    def test_invalid(self):
        for raw in ["-1", "0", "0.0001", "NaN", "Infinity", "abc"]:
            with self.assertRaises(Problem):
                place(self.user, uuid4(), "", {self.u.pk: raw})

    def test_staff(self):
        user=User.objects.create(username='cashier')
        self.client.force_login(user)
        for url in ['users','settings','data-tools','stock/quick-correction']:
            self.assertRedirects(self.client.get('/'+url+'/'),'/pos/',fetch_redirect_response=False)
        self.assertEqual(self.client.get('/pos/').status_code,200)
        self.assertEqual(self.client.get('/guta/').status_code,404)
    def test_order_api(self):
        import json
        payload={'cart_json':json.dumps([{'unit_id':self.u.id,'quantity':0.25,'discount':50}]),'sale_discount':'100','key':str(uuid4()),'customer_name':'Test'}
        for i in range(2):
            r=self.client.post('/pos/checkout/',payload)
            self.assertEqual(r.status_code,200)
        self.assertEqual(Order.objects.count(),2)
        o=Order.objects.last()
        self.assertEqual(o.total,600)
        self.assertFalse(Sale.objects.exists())
        self.client.post(r.json()['url'],dict(action='verify',line=[o.lines.first().pk]))
        self.client.post(r.json()['url'],dict(action='pay',method='mobile_money',version=order_version(Order.objects.get(pk=o.pk))))
        self.assertEqual(Sale.objects.get().grand_total,600)
    def test_credit(self):
        self.o.customer='Asha'
        self.o.save()
        self.verify()
        self.client.post(self.url,dict(action='pay',method='debt',version=order_version(Order.objects.get(pk=self.o.pk))))
        self.assertContains(self.client.get(self.url),'RISITI YA MKOPO')
        self.assertEqual(Sale.objects.get().customer.current_balance,137250)
    def test_sw_en(self):
        self.assertContains(self.client.get('/'),'Muhtasari wa biashara')
        self.client.post('/language/',{'lang':'en'})
        self.assertContains(self.client.get('/'),'Business overview')
        self.client.logout()
        self.assertContains(self.client.get('/login/'),'Karibu tena')
    def test_can_correct_cost(self):
        from .cost_review import preview,apply_correction
        self.verify()
        self.pay()
        b=self.p.batches.first()
        plan=preview(b,'1600',self.user)
        apply_correction(b.pk,'1600','Invoice',plan['digest'],self.user)
        self.assertEqual(Sale.objects.get().cogs_total,101100)
    def test_void_receipt(self):
        self.verify()
        self.pay()
        from .services import void_sale
        void_sale(sale=Sale.objects.get(),user=self.user,reason='Correction')
        self.assertEqual(self.p.stock_qty,100)
        self.assertContains(self.client.get(self.url),'MAUZO YAMEFUTWA')

    def test_order_list_metrics_and_filters(self):
        from django.utils import timezone
        self.o.customer='Asha'
        self.o.phone='0712345678'
        self.o.save(update_fields=['customer','phone'])
        second=place(self.user,uuid4(),'Juma',{self.u.pk:'1'})
        today=timezone.localdate().isoformat()
        r=self.client.get('/orders/',{'q':'0712345678','start':today,'end':today})
        self.assertEqual([o.pk for o in r.context['orders']],[self.o.pk])
        self.assertEqual(r.context['stats'][0]['count'],1)
        self.assertEqual(r.context['stats'][0]['total'],Decimal('137250'))
        self.assertEqual(r.context['orders'][0].line_count,2)
        self.assertEqual(r.context['open_total'],Decimal('137250'))
        r=self.client.get('/orders/',{'sort':'amount'})
        self.assertEqual([o.pk for o in r.context['orders']],[self.o.pk,second.pk])
        self.assertEqual(r.context['open_total'],Decimal('140250'))
        self.assertEqual(self.client.get('/orders/',{'end':'2000-01-01'}).context['orders'].paginator.count,0)
        self.assertEqual(self.client.get('/orders/',{'start':'invalid'}).context['orders'].paginator.count,0)
        self.assertEqual(self.client.get('/').context['order_flow']['total'],Decimal('140250'))

    def test_order_status_and_receipt_filter(self):
        self.verify()
        r=self.client.get('/orders/',{'status':'verified'})
        self.assertEqual(r.context['stats'][1]['count'],1)
        self.assertEqual(r.context['orders'][0].pk,self.o.pk)
        self.pay()
        sale=Sale.objects.get()
        r=self.client.get('/orders/',{'q':sale.receipt_no,'status':'paid'})
        self.assertEqual(r.context['stats'][2]['total'],Decimal('137250'))
        self.assertEqual(r.context['orders'][0].pk,self.o.pk)
        self.assertContains(self.client.get(self.url),'RISITI YA MAUZO TASLIMU')
        from .services import void_sale
        void_sale(sale=sale,user=self.user,reason='Correction')
        r=self.client.get('/orders/',{'status':'voided'})
        self.assertEqual(r.context['stats'][2]['count'],0)
        self.assertEqual(r.context['stats'][5]['count'],1)
        self.assertEqual(r.context['orders'][0].effective_status,'voided')
        self.assertEqual(r.context['open_total'],0)

    def test_flags_and_demo_isolation(self):
        from django.core.management import call_command, CommandError
        with self.assertRaises(CommandError):
            call_command('seed_kijo_demo')
        self.client.logout()
        r=self.client.get('/login/')
        self.assertContains(r,'core/flags/tz.svg')
        self.assertContains(r,'core/flags/gb.svg')
        self.assertContains(r,'aria-label="Kiswahili"')
        self.assertNotContains(r,'DEMO ONLY')

    def test_add_item_reservation_and_stale_forms(self):
        old_version = order_version(self.o)
        payload = dict(action='add', unit_id=self.u.pk, quantity='0.5', version=old_version)
        self.client.post(self.url, payload)
        self.client.post(self.url, payload)  # same stale form must not duplicate the addition
        self.o.refresh_from_db()
        self.assertEqual(self.o.lines.count(),3)
        self.assertEqual(self.o.total,Decimal('138750'))
        self.assertEqual(reserved(self.p),Decimal('51.25'))
        self.assertEqual(self.p.stock_qty,100)
        self.assertEqual(Order.objects.count(),1)
        self.client.post(self.url, dict(action='add',unit_id=self.b.pk,quantity='1',version=order_version(self.o)))
        self.assertEqual(self.o.lines.count(),3) # insufficient unreserved stock
        self.verify()
        verified_version=order_version(self.o)
        self.client.post(self.url,dict(action='add',unit_id=self.u.pk,quantity='0.25',version=verified_version))
        self.o.refresh_from_db()
        self.assertEqual(self.o.status,'pending')
        self.assertIsNone(self.o.verified_at)
        self.assertEqual(self.o.lines.count(),4)
        self.assertEqual(self.o.total,Decimal('139500'))
        self.verify()
        self.client.post(self.url,dict(action='pay',method='mobile_money',version=verified_version))
        self.assertFalse(Sale.objects.exists()) # old payment screen
        self.pay('140000')
        self.assertEqual(Sale.objects.get().grand_total,Decimal('139500'))
        self.assertEqual(self.p.stock_qty,Decimal('48.5'))
        self.assertEqual(reserved(self.p),0)
        self.client.post(self.url,dict(action='add',unit_id=self.u.pk,quantity='1',version=order_version(Order.objects.get(pk=self.o.pk))))
        self.assertEqual(self.o.lines.count(),4)  # closed order is immutable

    def test_credit_customer_at_payment(self):
        self.verify()
        version=order_version(self.o)
        for name in ('','   '):
            self.client.post(self.url,dict(action='pay',method='debt',customer_name=name,version=version))
            self.assertFalse(Sale.objects.exists())
        self.client.post(self.url,dict(action='pay',method='debt',customer_name=' Asha Test ',customer_phone='0712345678',version=version))
        sale=Sale.objects.get()
        self.assertEqual(sale.customer.name,'Asha Test')
        self.assertEqual(sale.customer.phone,'0712345678')
        self.assertEqual(sale.customer.current_balance,137250)
        self.o.refresh_from_db()
        self.assertEqual(self.o.customer,'Asha Test')
        self.assertContains(self.client.get(self.url),'RISITI YA MKOPO')
        self.assertContains(self.client.get(f'/sales/{sale.pk}/'),'RISITI YA MKOPO')

    def test_print_payload_and_settings(self):
        import base64
        r=self.client.get(self.url)
        self.assertContains(r,'data-kijo-print')
        self.assertNotContains(r,'window.print()')
        receipt=r.context['receipt']
        self.assertIn('ODA - HAIJALIPWA',receipt['text'])
        self.assertIn('Hii si risiti ya malipo.',receipt['text'])
        self.assertEqual(base64.b64decode(receipt['base64']).decode('cp1252'),receipt['text'])
        self.assertTrue(all(len(line)<=42 for line in receipt['text'].splitlines()))
        self.verify()
        self.pay()
        r=self.client.get(self.url)
        self.assertIn('2,750',r.context['receipt']['text'])
        sale=Sale.objects.get()
        self.assertEqual(r.context['receipt'],self.client.get(f'/sales/{sale.pk}/').context['receipt'])
        self.assertEqual(self.client.get('/printer/').status_code,200)

    def test_qz_signature_is_checked_and_private(self):
        import json, time, base64, hashlib, tempfile
        from pathlib import Path
        from Crypto.Hash import SHA512
        from Crypto.PublicKey import RSA
        from Crypto.Signature import pkcs1_15
        from django.test import override_settings
        with tempfile.TemporaryDirectory() as tmp:
            key=RSA.generate(2048)
            keypath=Path(tmp)/'private-key.pem';keypath.write_bytes(key.export_key())
            certpath=Path(tmp)/'missing.txt'
            with override_settings(QZ_PRIVATE_KEY_PATH=keypath,QZ_CERT_PATH=certpath):
                self.assertEqual(self.client.get('/qz/cert/').status_code,503)
                raw=json.dumps({'call':'printers.find','params':{},'timestamp':int(time.time()*1000)},separators=(',',':')).encode()
                r=self.client.post('/qz/sign/',raw,content_type='application/json')
                self.assertEqual(r.status_code,200)
                pkcs1_15.new(key.public_key()).verify(SHA512.new(hashlib.sha256(raw).hexdigest().encode()),base64.b64decode(r.content))
                invalid=json.dumps({'call':'file.write','params':{},'timestamp':int(time.time()*1000)})
                self.assertEqual(self.client.post('/qz/sign/',invalid,content_type='application/json').status_code,400)
                self.assertEqual(self.client.post('/qz/sign/',b'a'*64,content_type='text/plain').status_code,400)
                self.client.logout()
                self.assertEqual(self.client.get('/qz/cert/').status_code,302)
                self.assertEqual(self.client.post('/qz/sign/',raw,content_type='application/json').status_code,302)

    def test_configurable_receipt_header_and_history(self):
        from .receipt_print import order_receipt, sale_receipt
        import base64
        self.verify()
        self.pay()
        original = Order.objects.get(pk=self.o.pk)
        old_text = order_receipt(original)['text']
        self.assertNotIn('TIN:',old_text)
        pending = place(self.user,uuid4(),'Test customer',{self.u.pk:'1'})
        form_data = dict(name='KIJO FOOD LOVERS',address='Eneo la mfano',phone='000 000 0000',
                         tin='000-000-000',domain='kijofoodlovers.store',receipt_footer='Karibu tena',
                         currency='TZS',low_stock_default='5')
        r=self.client.post('/settings/',form_data)
        self.assertRedirects(r,'/settings/')
        shop=ShopSettings.get_solo()
        self.assertEqual(shop.tin,'000-000-000')
        pending.refresh_from_db()
        original.refresh_from_db()
        self.assertEqual(original.shop,self.o.shop)
        self.assertEqual(order_receipt(original)['text'],old_text)
        till=order_receipt(pending)
        expected=['KIJO FOOD LOVERS','Eneo la mfano','Simu: 000 000 0000','TIN: 000-000-000']
        self.assertEqual([line.strip() for line in till['text'].splitlines()[:4]],expected)
        self.assertEqual(base64.b64decode(till['base64']).decode('cp1252'),till['text'])
        self.assertNotIn('kijofoodlovers.store',till['text'])
        self.assertEqual(order_receipt(pending,True)['text'].splitlines()[2].strip(),'Phone: 000 000 0000')
        new=place(self.user,uuid4(),'',{self.u.pk:'0.5'})
        self.assertEqual(new.shop['tin'],'000-000-000')
        self.assertContains(self.client.get('/settings/'),'name="tin"')
        test=base64.b64decode(self.client.get('/printer/').context['test_payload']).decode('cp1252')
        self.assertIn('TIN: 000-000-000',test)
        self.client.post(f'/order/{new.pk}/',dict(action='verify',line=[new.lines.first().pk]))
        self.client.post(f'/order/{new.pk}/',dict(action='pay',method='mobile_money',version=order_version(Order.objects.get(pk=new.pk))))
        new.refresh_from_db()
        self.assertIn('TIN: 000-000-000',sale_receipt(new.sale)['text'])
        form_data.update(name='New name',tin='111-111-111')
        self.assertRedirects(self.client.post('/settings/',form_data),'/settings/')
        new.refresh_from_db()
        self.assertEqual(new.shop['name'],'KIJO FOOD LOVERS')
        self.assertEqual(new.shop['tin'],'000-000-000')

    def test_settings_requires_admin_and_blank_tin(self):
        user=User.objects.create(username='testcashier')
        self.client.force_login(user)
        r=self.client.post('/settings/',dict(name='Unauthorised',tin='123'))
        self.assertRedirects(r,'/pos/',fetch_redirect_response=False)
        self.assertEqual(ShopSettings.get_solo().name,'KIJO FOOD LOVERS')
        self.assertEqual(ShopSettings.get_solo().tin,'')
