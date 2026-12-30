from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.contrib.auth import logout
from .branch_context import branch_scope
from .models import Branch

class BranchMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.user.is_authenticated:
            with branch_scope(1):
                return self.get_response(request)
        profile = getattr(request.user, 'profile', None)
        admin = request.user.is_superuser or getattr(profile, 'role', '') == 'admin'
        branches = Branch.objects.filter(active=True)
        assigned = getattr(profile, 'branch_id', 1)
        selected = request.session.get('active_branch', assigned) if admin else assigned
        branch = branches.filter(pk=selected).first()
        if admin and branch is None:
            branch = branches.filter(pk=assigned).first() or branches.first()
        if branch is None:
            logout(request)
            return redirect('login')
        request.branch = branch
        request.branch_admin = admin
        exempt = request.path in ('/language/', '/login/', '/logout/', '/qz/sign/', '/branches/switch/')
        if request.method == 'POST' and not exempt:
            supplied = request.headers.get('X-Kijo-Branch') or request.POST.get('branch_context')
            if (supplied and str(supplied) != str(branch.pk)) or (not supplied and Branch.objects.count() > 1):
                msg = 'Tawi limebadilika. Fungua ukurasa tena. / Branch changed. Reload the page.'
                if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json':
                    return JsonResponse({'ok': False, 'error': msg}, status=409)
                return HttpResponse(msg, status=409, content_type='text/plain')
        with branch_scope(branch.pk):
            return self.get_response(request)
