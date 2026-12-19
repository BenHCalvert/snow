import json,sys,statistics as st
recs=[json.loads(l) for l in open(sys.argv[1])]
print("exit",[r for r in recs if r.get("exit")])
rq=[r for r in recs if not r.get("exit")]
groups={}
for r in rq: groups.setdefault((r["host"],r["path"]),[]).append(r)
for k,rs in groups.items():
    d=[(r["end"] or 0)-r["start"] for r in rs]; tt=[r.get("ttfb") for r in rs if r.get("ttfb")]
    over=[r for r in rs if r.get("timeout") and (r["end"] or 1e9)-r["start"]>=r["timeout"]-0.5]
    print(k,"n",len(rs),"status",sorted({str(r.get("status")) for r in rs}),"bytes",sum(r.get("bytes") or 0 for r in rs),
      "dur min/p50/max %.1f/%.1f/%.1f sum %.0f"%(min(d),st.median(d),max(d),sum(d)),
      "ttfb p50/max %.1f/%.1f"%(st.median(tt),max(tt)) if tt else "", "timeouts(param) %s"%sorted({round(r['timeout'] or 0) for r in rs}),
      "at/over deadline",len(over), "span %.1f-%.1f"%(min(r["start"] for r in rs), max((r["end"] or 0) for r in rs)))
errs=[r for r in rq if r.get("error")]
print("errors",len(errs)); [print(" ",e) for e in errs[:10]]
print("hdr sample",[r.get("hdr") for r in rq[:2]])
