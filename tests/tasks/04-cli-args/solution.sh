cat > greet.py <<'E'
import argparse
p = argparse.ArgumentParser()
p.add_argument("name")
p.add_argument("--times", type=int, default=1)
p.add_argument("--shout", action="store_true")
a = p.parse_args()
line = f"Hello, {a.name}!"
for _ in range(a.times):
    print(line.upper() if a.shout else line)
E
