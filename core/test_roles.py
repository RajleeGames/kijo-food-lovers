from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from .models import Branch, Order, ShopSettings, Product, Category, ProductUnit
from .branch_context import branch_scope
from .checkout import place
from .services import add_opening_stock
from uuid import uuid4

@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class Roles(TestCase):
    def setUp(self):
        self.b=Branch.objects.create(name='Manager branch',code='B')
        self.manager=User.objects.create_user('manager',password='test')
        self.manager.profile.role='manager';self.manager.profile.branch=self.b;self.manager.profile.save()
        self.admin=User.objects.create_user('owner',password='test',is_superuser=True)
        self.cashier=User.objects.create_user('cashier',password='test')
        self.p=Product.objects.create(name='Rice',category=Category.objects.create(name='Food'),base_unit='KG')
        self.u=ProductUnit.objects.create(product=self.p,name='Kilo',symbol='kg',conversion_to_base=1,selling_price=3000)
        add_opening_stock(product=self.p,quantity_base=20,unit_cost_base=1000,reference='',user=self.admin)
        self.order=place(self.admin,uuid4(),'',{self.u.pk:'1'})
        with branch_scope(self.b.pk):
            add_opening_stock(product=self.p,quantity_base=5,unit_cost_base=1000,reference='',user=self.manager)
            self.local=place(self.manager,uuid4(),'',{self.u.pk:'1'})
        self.client.force_login(self.manager)
    def test_manager_branch_permissions(self):
        for path in ['/','/pos/','/orders/','/sales/','/stock/','/stock/quick-correction/','/stock/print-count/','/purchases/','/purchases/add/','/expenses/','/debts/','/reports/','/end-day/','/data-tools/','/ninaowadai/',f'/stock/product/{self.p.pk}/']:
            r=self.client.get(path)
            self.assertEqual(r.status_code,200,path)
            self.assertEqual(r.context['active_branch'].pk,self.b.pk,path)
        for path in ['/branches/','/branches/add/','/branches/transfers/','/users/','/users/add/','/settings/','/products/','/products/add/','/data-tools/backup/','/stock/cost-review/',f'/products/{self.p.pk}/edit/']:
            self.assertEqual(self.client.get(path).status_code,302,path)
        self.client.post('/branches/switch/',{'branch':1})
        self.assertEqual(self.client.get('/').context['active_branch'].pk,self.b.pk)
        self.assertEqual(self.client.get(f'/order/{self.order.pk}/').status_code,404)
        self.assertEqual(self.client.get(f'/order/{self.local.pk}/').status_code,200)
        self.assertNotContains(self.client.get('/reports/'),'href="/branches/"')
        self.assertNotContains(self.client.get('/data-tools/'),'href="/data-tools/backup/"')
    def test_admin_can_assign_manager(self):
        self.client.force_login(self.admin)
        r=self.client.post('/users/add/',dict(username='newmanager',password='test123456',first_name='M',last_name='',is_active='on',role='manager',branch=self.b.pk,branch_context=1))
        self.assertEqual(r.status_code,302)
        self.assertEqual(User.objects.get(username='newmanager').profile.role,'manager')
    def test_cashier_still_restricted(self):
        self.client.force_login(self.cashier)
        for path in ['/stock/','/reports/','/branches/','/users/','/data-tools/','/debts/']:
            self.assertEqual(self.client.get(path).status_code,302)
        self.assertEqual(self.client.get('/pos/').status_code,200)
