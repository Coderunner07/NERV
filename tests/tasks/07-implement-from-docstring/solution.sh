cat > roman.py <<'E'
def to_roman(n):
    if not 1 <= n <= 3999:
        raise ValueError(n)
    out = ""
    for v, s in zip((1000,900,500,400,100,90,50,40,10,9,5,4,1), "M CM D CD C XC L XL X IX V IV I".split()):
        k, n = divmod(n, v)
        out += s * k
    return out
E
