import sys, json, time, threading, http.client
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,'/workspace/task_work')
from api import login, TOKENS
login("viewer","viewer-wangxu-demo")
TOKEN=TOKENS["viewer"]
LIMIT=200
# sample 240 offsets spread across the whole range
offsets = [int(i*200000/240//LIMIT)*LIMIT for i in range(240)]

def fetch(args):
    host,port,off = args
    t0=time.time()
    try:
        c=http.client.HTTPConnection(host,port,timeout=15)
        c.request("GET",f"/sample-runs/1?limit={LIMIT}&offset={off}",headers={"Authorization":"Bearer "+TOKEN,"Connection":"close"})
        r=c.getresponse(); body=r.read(); c.close()
        assert r.status==200, (r.status,body[:120])
        return len(json.loads(body)["samples"]), time.time()-t0, None
    except Exception as e:
        return 0, time.time()-t0, repr(e)

for host,port,w in [("host.docker.internal",19397,32),("host.docker.internal",18397,32),("host.docker.internal",19397,64)]:
    t0=time.time(); res=[]; errs=[]
    with ThreadPoolExecutor(max_workers=w) as ex:
        for n,dt,err in ex.map(fetch,[(host,port,o) for o in offsets]):
            res.append(dt)
            if err: errs.append(err)
    el=time.time()-t0
    res.sort()
    print(f"{host}:{port} w={w} 240pages fresh-conn: elapsed={el:.1f}s throughput={240/el:.1f}pg/s p50={res[120]*1000:.0f}ms p95={res[228]*1000:.0f}ms max={res[-1]*1000:.0f}ms errs={len(errs)} {errs[:2]}", flush=True)
