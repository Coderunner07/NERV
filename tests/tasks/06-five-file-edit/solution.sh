printf '\n\ndef money(amount):\n    return f"{amount:.2f} {CURRENCY}"\n' >> settings.py
for n in invoice receipt quote refund; do
  printf 'from settings import money\n\n\ndef %s_line(amount):\n    return "%s: " + money(amount)\n' $n $n > $n.py
done
