python3 -c 'from roman import to_roman as r
assert [r(1),r(4),r(9),r(40),r(1994),r(3999)]==["I","IV","IX","XL","MCMXCIV","MMMCMXCIX"]
for bad in (0,4000):
    try: r(bad); raise SystemExit(1)
    except ValueError: pass'
