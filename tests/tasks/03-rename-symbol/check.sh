! grep -rwn calc --include='*.py' . && python3 -c 'from core import compute_total' && python3 main.py | grep -qx 'Total: 6'
