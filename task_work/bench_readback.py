import sys, json, time, threading, http.client
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,'/workspace/task_work')
from api import login, TOKENS
login("viewer","viewer-wangxu-demo")
TOKEN = TOKENS["viewer"]
LIMIT=200; TOTAL=200000; PAGES=TOTAL//LIMIT

def run(host, port, workers, keepalive):
    local = threading.local()
    def conn():
        if keepalive:
            c = getattr(local,'c',None)
            if c is None:
                c = http.client.HTTPConnection(host, port, timeout=30)
                local.c = c
            return c
        return http.client.HTTPConnection(host, port, timeout=30)
    def fetch(off):
        path=f"/sample-runs/1?limit={LIMIT}&offset={off}"
        t0=time.time()
        c=conn()
        try:
            c.request("GET", path, headers={"Authorization":"Bearer "+TOKEN})
            r=c.getresponse(); body=r.read()
            if r.status!=200: raise RuntimeError((r.status, body[:200]))
            dt=time.time()-t0
            return len(json.loads(body)["samples"]), dt
        finally:
            if not keepalive: c.close()
    offs=list(range(0,TOTAL,LIMIT))
    t0=time.time(); n=0; lats=[]
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for cnt,dt in ex.map(fetch, offs):
            n+=cnt; lats.append(dt)
    el=time.time()-t0
    lats.sort()
    print(f"{host}:{port} w={workers} keepalive={keepalive}: rows={n} elapsed={el:.2f}s "
          f"page ms p50={lats[len(lats)//2]*1000:.0f} p95={lats[int(len(lats)*0.95)]*1000:.0f} max={lats[-1]*1000:.0f}")

if __name__=="__main__":
    for host,port in [("host.docker.internal",19397),("host.docker.internal",18397)]:
        for w in (8,16,32):
            run(host,port,w,True)
