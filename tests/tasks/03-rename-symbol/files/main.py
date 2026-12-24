from core import calc
from report import report

items = [{"price": 3, "qty": 2}]
assert calc(items) == 6
print(report(items))
