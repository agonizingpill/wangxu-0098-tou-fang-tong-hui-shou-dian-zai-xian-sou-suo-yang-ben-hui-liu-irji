"""Tiny API helper for the wangxu-0098 task."""
import json, sys, time, urllib.request, urllib.error

BASE = "http://host.docker.internal:18397"
TOKENS = {}

def login(role, pw):
    body = json.dumps({"username": role, "password": pw}).encode()
    req = urllib.request.Request(BASE + "/auth/login", data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        d = json.load(r)
    TOKENS[role] = d["access_token"]
    return d

def call(method, path, role="viewer", body=None, timeout=30):
    url = BASE + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", "Bearer " + TOKENS[role])
    if data is not None:
        req.add_header("Content-Type", "application/json")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            dt = time.time() - t0
            try:
                return r.status, json.loads(raw), dt
            except Exception:
                return r.status, raw, dt
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), time.time() - t0
        except Exception:
            return e.code, raw.decode(errors="replace"), time.time() - t0

if __name__ == "__main__":
    role = sys.argv[1] if len(sys.argv) > 1 else "viewer"
    pw = {"viewer":"viewer-wangxu-demo","operator":"operator-wangxu-demo","admin":"admin-wangxu-demo"}[role]
    d = login(role, pw)
    print("login", role, d["role"], "token-len", len(d["access_token"]))
    st, me, dt = call("GET", "/auth/me", role)
    print("me", st, me, f"{dt*1000:.0f}ms")
    st, pol, dt = call("GET", "/serving-policy", role)
    print("policy", st, json.dumps(pol, ensure_ascii=False), f"{dt*1000:.0f}ms")
