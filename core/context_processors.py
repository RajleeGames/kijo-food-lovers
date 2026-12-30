from .models import ShopSettings, Branch
from django.conf import settings
from .decorators import can_manage_branch

def shop_context(request):
    return {'shop': ShopSettings.get_solo(), 'en': request.session.get('lang')=='en',
            'kijo_demo': getattr(settings,'KIJO_DEMO',False),
            'branch_manager': can_manage_branch(request.user),
            'active_branch': getattr(request,'branch',None), 'branch_admin': getattr(request,'branch_admin',False),
            'branch_choices': Branch.objects.filter(active=True) if getattr(request,'branch_admin',False) else []}
