from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from .models import SmsCampaign,SmsContact,SmsMessage,SmsSettings,SmsTemplate,Customer,Branch
from .sms import process_one

@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SmsCenterTests(TestCase):
    def setUp(self):
        self.admin=User.objects.create_user('owner',password='test',is_superuser=True)
        self.client.force_login(self.admin)
    def post(self,path,data=None):
        return self.client.post(path,{'branch_context':'1',**(data or {})})
    def draft(self,**kwargs):
        self.post('/sms/compose/',{'title':'Test','body':'Asante','source':'manual','numbers':'0712345678\n+255712345678\n0623456789',**kwargs})
        return SmsCampaign.objects.first()
    def confirm(self,c):
        return self.post(f'/sms/campaigns/{c.pk}/confirm/',{'confirm':'yes'})
    def test_pages_and_simulation(self):
        for path in ('','compose/','campaigns/','contacts/','contacts/new/','templates/','templates/new/','automations/','history/','settings/'):
            self.assertEqual(self.client.get('/sms/'+path).status_code,200,path)
        c=self.draft()
        self.assertEqual(c.recipient_count,2)
        self.assertFalse(SmsMessage.objects.exists())
        for _ in range(2):self.confirm(c)
        self.assertEqual(SmsMessage.objects.filter(campaign=c,status='simulated').count(),2)
        self.assertEqual(self.client.get('/sms/history/?campaign='+str(c.pk)).context['total'],2)
        self.assertEqual(self.client.get('/sms/campaigns/').status_code,200)
        self.assertEqual(self.client.get(f'/sms/campaigns/{c.pk}/').status_code,200)
    def test_bad_numbers_and_permission(self):
        self.assertIsNone(self.draft(numbers='abc'))
        self.assertIsNone(self.draft(numbers='0712345678',body='Hello 😃'))
        obj=SmsContact.objects.create(branch_id=1,name='Test',phone='255712345678')
        self.assertIsNone(self.draft(numbers=obj.phone))
        obj.opted_in=True;obj.save()
        c=self.draft(source='selected',contacts=[str(obj.pk)])
        self.assertEqual(c.recipient_count,1)
        obj.opted_in=False;obj.save()
        self.confirm(c)
        self.assertFalse(SmsMessage.objects.exists())
        c.refresh_from_db();self.assertEqual(c.state,'draft')
    def test_customer_import_and_templates(self):
        Customer.objects.create(branch_id=1,name='A',phone='0712345678')
        self.post('/sms/contacts/sync/')
        obj=SmsContact.objects.get()
        self.assertFalse(obj.opted_in)
        self.post(f'/sms/contacts/{obj.pk}/edit/',{'name':'A','phone':obj.phone,'opted_in':'yes'})
        self.post('/sms/contacts/sync/')
        obj.refresh_from_db();self.assertTrue(obj.opted_in)
        self.post('/sms/templates/new/',{'title':'Thanks','body':'Asante','active':'yes'})
        self.assertEqual(SmsTemplate.objects.get().body,'Asante')
    @override_settings(KIJO_BEEM_API_KEY='fake',KIJO_BEEM_SECRET_KEY='fake',KIJO_SMS_LIVE_ENABLED=True)
    @patch('core.sms.provider_request')
    def test_queue_and_cancel(self,api):
        conf=SmsSettings.get_solo();conf.mode='live';conf.save()
        c=self.draft();self.confirm(c)
        api.assert_not_called()
        self.assertEqual(SmsMessage.objects.filter(status='queued').count(),2)
        self.post(f'/sms/campaigns/{c.pk}/cancel/')
        self.assertEqual(SmsMessage.objects.filter(status='skipped').count(),2)
        self.assertFalse(process_one());api.assert_not_called()
    def test_changed_settings_and_branch_scope(self):
        c=self.draft();conf=SmsSettings.get_solo();conf.sender='OTHER';conf.save();self.confirm(c)
        self.assertFalse(SmsMessage.objects.exists())
        branch=Branch.objects.create(name='Other',code='OTHER')
        user=User.objects.create_user('manager',password='test');user.profile.role='manager';user.profile.branch=branch;user.profile.save()
        self.client.force_login(user)
        self.assertEqual(self.client.get(f'/sms/campaigns/{c.pk}/').status_code,404)
        self.assertEqual(self.client.get('/sms/compose/').status_code,302)
        self.assertEqual(self.client.get('/sms/campaigns/').context['page'].paginator.count,0)
    def test_settings_sections_do_not_reset_other_fields(self):
        conf=SmsSettings.get_solo();conf.credit_enabled=False;conf.save()
        self.post('/sms/settings/',{'sender':'KIJO FOOD','mode':'test','blocked_numbers':'0712345678'})
        conf.refresh_from_db();self.assertFalse(conf.credit_enabled);self.assertEqual(conf.blocked_numbers,'255712345678')
        self.post('/sms/automations/',{'sale_enabled':'on'})
        conf.refresh_from_db();self.assertEqual(conf.blocked_numbers,'255712345678');self.assertFalse(conf.repayment_enabled)
