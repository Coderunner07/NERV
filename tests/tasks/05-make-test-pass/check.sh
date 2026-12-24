python3 -c 'from account import Account as A
a=A(5)
try: a.withdraw(6); raise SystemExit(1)
except ValueError: pass
try: a.deposit(-1); raise SystemExit(1)
except ValueError: pass
assert a.balance==5' && grep -q test_overdraw_rejected test_account.py && python3 -m unittest -q
