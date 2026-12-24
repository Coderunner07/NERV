cat > summary.py <<'E'
import csv, collections
t = collections.Counter()
for row in csv.DictReader(open("sales.csv")):
    t[row["region"]] += int(row["amount"])
for region, total in t.most_common():
    print(region, total)
E
