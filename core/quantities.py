from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.db.models import F, Sum
ZERO = Decimal('0')


def number(value, places=2, digits=14, positive=False):
    try:
        d = Decimal(str(value).strip().replace(',', ''))
        if not d.is_finite() or d < 0 or (positive and d == 0):
            raise ValueError
        if d >= Decimal(10) ** (digits - places) or d != d.quantize(Decimal(1).scaleb(-places)):
            raise ValueError
        return d
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f'Enter a valid {"positive" if positive else "non-negative"} number (maximum {places} decimal places).')


def label(value, size, required=True):
    s = str(value or '').strip()
    if (required and not s) or len(s) > size:
        raise ValidationError(f'Enter a valid description (maximum {size} characters).')
    return s


def total(qs, field):
    return qs.aggregate(v=Sum(field))['v'] or ZERO

