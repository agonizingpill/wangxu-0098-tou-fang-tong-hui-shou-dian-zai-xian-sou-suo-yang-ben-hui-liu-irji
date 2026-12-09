import time, hashlib, os
import psycopg
DSN="postgresql://wangxu:wangxu-local-only@host.docker.internal:17897/wangxu"
with psycopg.connect(DSN) as conn:
    # 1) pure SQL aggregate + checksum
    t=time.perf_counter()
    row=conn.execute("""SELECT count(*),
        count(*) FILTER (WHERE outcome='accepted'),
        count(*) FILTER (WHERE outcome='declined'),
        coalesce(md5(string_agg(search_id||':'||point_code||':'||revision_id||':'||feedback_id||':'||outcome, '|' ORDER BY search_id,point_code)),'')
        FROM drop_samples WHERE run_id=1""").fetchone()
    print("SQL agg+checksum %.3fs" % (time.perf_counter()-t), row[0], row[1], row[2], row[3][:16])

    # 2) COPY to client, hash bytes
    t=time.perf_counter(); h=hashlib.sha256(); nbytes=0; nlines=0
    with conn.cursor() as cur:
        cur.execute("COPY (SELECT search_id,point_code,revision_id,feedback_id,outcome FROM drop_samples WHERE run_id=1 ORDER BY search_id,point_code) TO STDOUT")
        for chunk in cur.stream():
            h.update(chunk); nbytes += len(chunk); nlines += chunk.count(b"\n")
    print("COPY stream %.3fs bytes=%d lines=%d sha=%s" % (time.perf_counter()-t, nbytes, nlines, h.hexdigest()[:16]))

    # 3) COPY all columns to file via psycopg copy? same as above with features
    t=time.perf_counter(); nbytes=0
    with conn.cursor() as cur:
        cur.execute("COPY (SELECT * FROM drop_samples WHERE run_id=1 ORDER BY search_id,point_code) TO STDOUT")
        for chunk in cur.stream():
            nbytes += len(chunk)
    print("COPY all-cols %.3fs bytes=%d (%.1f MB)" % (time.perf_counter()-t, nbytes, nbytes/1e6))
