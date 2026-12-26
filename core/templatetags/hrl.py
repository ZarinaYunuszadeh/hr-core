from django import template
from django.utils.safestring import mark_safe

from ..i18n import t as translate

register = template.Library()


@register.simple_tag(name="t")
def t(text):
    # Тексты и переводы наши собственные, не пользовательские; кавычку экранируем, чтобы не ломать атрибуты
    return mark_safe(translate(text).replace('"', "&quot;"))
