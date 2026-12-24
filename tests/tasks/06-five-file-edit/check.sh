python3 -c 'from settings import money; assert money(5)=="5.00 USD"
from invoice import invoice_line as i
from receipt import receipt_line as r
from quote import quote_line as q
from refund import refund_line as f
assert [i(5),r(2.5),q(0),f(1.239)]==["invoice: 5.00 USD","receipt: 2.50 USD","quote: 0.00 USD","refund: 1.24 USD"]' && [ $(grep -l 'money(' invoice.py receipt.py quote.py refund.py | wc -l) -eq 4 ]
