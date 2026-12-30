import json,re
from pathlib import Path
from django import template
from django.utils.translation import get_language
register=template.Library()
words=json.loads((Path(__file__).resolve().parents[1]/"sw.json").read_text())
@register.filter
def sw_text(value):
    if get_language()!='sw': return value
    k=str(value).strip().casefold()
    match=re.fullmatch(r'([\d.]+%) (up|down) from (yesterday|previous period)',k)
    if match:
        return ('Ongezeko la ' if match[2]=='up' else 'Punguzo la ')+match[1]+(' tangu jana' if match[3]=='yesterday' else ' tangu kipindi kilichopita')
    return words.get(k,value)
