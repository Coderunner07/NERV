#!/bin/bash
# Self-check for the one security rule in the app: which links it will send the key to.
set -euo pipefail
cd "$(dirname "$0")"
t=$(mktemp -d)
{ echo 'import Foundation'
  sed -n '/^struct Server:/,/^}/p' NERV/Client.swift
  cat <<'SWIFT'
for ok in ["http://127.0.0.1:8078/#k", "http://localhost/#k", " http://100.64.1.2:8078/#k\n", "http://100.127.0.1/#k"] {
    precondition(Server(link: ok) != nil, "refused \(ok)")
}
for bad in ["https://100.70.1.1/#k", "http://100.128.0.1/#k", "http://100.63.0.1/#k", "http://192.168.1.2/#k", "http://example.com/#k",
            "http://127.0.0.1.evil.com/#k", "http://127.0.0.1@evil.com/#k", "http://100.70.1.1.evil.com/#k", "http://127.0.0.1:8078/", "http://127.0.0.1/#"] {
    precondition(Server(link: bad) == nil, "accepted \(bad)")
}
print("link rules ok")
SWIFT
} > "$t/main.swift"
swiftc -o "$t/check" "$t/main.swift"
"$t/check"
rm -r "$t"
