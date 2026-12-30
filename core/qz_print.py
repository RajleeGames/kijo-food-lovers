"""QZ Tray local terminal printer configuration and restricted request signing."""
import base64
import hashlib
import json
import math
import time
from pathlib import Path
from Crypto.Hash import SHA512
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST
from .models import ShopSettings
from .receipt_print import Ticket

MAX_SIGN_BYTES = 256 * 1024

def response(message, status=200):
    return HttpResponse(message, status=status, content_type='text/plain; charset=utf-8')


@login_required
@never_cache
@require_GET
def certificate(request):
    try:
        cert = Path(settings.QZ_CERT_PATH).read_text(encoding='utf-8').strip()
        if '-----BEGIN CERTIFICATE-----' not in cert or '-----END CERTIFICATE-----' not in cert:
            raise ValueError('invalid certificate')
        return response(cert+'\n')
    except (OSError, UnicodeError, ValueError):
        return response('QZ certificate is missing or invalid. See printer settings.',503)


def valid_request(data):
    """Sign only printer discovery or a bounded, plain receipt to a named printer."""
    if not isinstance(data,dict) or set(data)-{'call','params','timestamp'}:
        return False
    if type(data.get('timestamp')) not in (int,float) or not math.isfinite(data['timestamp']) or abs(data['timestamp']-time.time()*1000)>600000:
        return False
    params=data.get('params')
    if data.get('call')=='printers.find':
        return isinstance(params,dict) and not set(params)-{'query'} and (params.get('query') is None or isinstance(params['query'],str))
    if data.get('call')!='print' or not isinstance(params,dict) or set(params)!={'printer','options','data'}:
        return False
    printer=params['printer']
    if not isinstance(printer,dict) or set(printer)!={'name'} or not isinstance(printer['name'],str) or not 0<len(printer['name'])<=250:
        return False
    options=params['options']
    if not isinstance(options,dict) or options.get('copies',1)!=1:
        return False
    # Local printer name only; do not sign paths, sockets, device APIs or arbitrary commands.
    parts=params['data']
    if not isinstance(parts,list) or len(parts)!=6:
        return False
    commands=('1B40','1B7410','1B2100',None,'1B6403','1D5600')
    for i,(part,command) in enumerate(zip(parts,commands)):
        if not isinstance(part,dict) or set(part)!={'type','format','flavor','data'}:
            return False
        if part['type']!='raw' or part['format']!='command' or part['flavor']!=('base64' if i==3 else 'hex'):
            return False
        if command is not None:
            if part['data']!=command:
                return False
        else:
            try:
                raw=base64.b64decode(part['data'],validate=True)
            except (TypeError,ValueError):
                return False
            if not raw or len(raw)>128*1024 or any(n<32 and n!=10 or n==127 for n in raw):
                return False
    return True


@login_required
@never_cache
@require_POST
def sign(request):
    content=request.body
    if len(content)>MAX_SIGN_BYTES:
        return response('Print request too large.',413)
    try:
        data=json.loads(content)
        if not valid_request(data):
            return response('Unsupported print request.',400)
    except (ValueError,TypeError,OverflowError):
        return response('Invalid print request.',400)
    try:
        key=RSA.import_key(Path(settings.QZ_PRIVATE_KEY_PATH).read_bytes())
        if not key.has_private():
            raise ValueError('invalid key')
        # QZ 2.1+ signs the hexadecimal SHA-256 hash of its original serialized message.
        digest=SHA512.new(hashlib.sha256(content).hexdigest().encode('ascii'))
        return response(base64.b64encode(pkcs1_15.new(key).sign(digest)).decode('ascii'))
    except (OSError,ValueError,IndexError,TypeError):
        return response('QZ private key is missing or invalid. See printer settings.',503)


@login_required
@never_cache
@require_GET
def setup(request):
    ticket = Ticket(ShopSettings.get_solo().receipt_snapshot(), request.session.get('lang')=='en')
    ticket.center('TEST PRINT / JARIBIO LA PRINTER')
    return render(request,'printer_setup.html',{
        'certificate_present': Path(settings.QZ_CERT_PATH).is_file(),
        'key_present': Path(settings.QZ_PRIVATE_KEY_PATH).is_file(),
        'qz_printer_name':getattr(settings,'QZ_PRINTER_NAME',''),
        'test_payload':ticket.finish()['base64'],
    })
