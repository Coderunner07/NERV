python3 - <<'E'
s = open("account.py").read()
s = s.replace("        self.balance += amount", "        if amount < 0:\n            raise ValueError\n        self.balance += amount")
s = s.replace("        self.balance -= amount", "        if amount > self.balance:\n            raise ValueError\n        self.balance -= amount")
open("account.py", "w").write(s)
E
