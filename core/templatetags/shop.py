from django import template

register = template.Library()


@register.simple_tag(takes_context=True)
def t(context, sw, en):
    return en if context.get("en") else sw


@register.filter
def n(x):
    return f"{x or 0:,.3f}".rstrip("0").rstrip(".")
