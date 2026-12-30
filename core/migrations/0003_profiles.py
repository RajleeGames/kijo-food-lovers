from django.db import migrations

def profiles(apps,schema_editor):
    User=apps.get_model('auth','User')
    Profile=apps.get_model('core','UserProfile')
    for user in User.objects.all():
        Profile.objects.get_or_create(user=user,defaults={'role':'admin' if user.is_superuser else 'cashier'})

class Migration(migrations.Migration):
    dependencies=[('core','0002_line_discount_order_bill_discount_order_phone_and_more')]
    operations=[migrations.RunPython(profiles,migrations.RunPython.noop)]
