from django import template

from spending import money

register = template.Library()
register.filter("cedis", money.cedis)
register.filter("short", money.short)
