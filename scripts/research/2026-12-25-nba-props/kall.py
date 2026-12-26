"""Every single-market pick since Nov 20: Kalshi's quote in the last hourly candle before tip-off, one request per day."""
import json,re,sys,time,unicodedata,datetime as dt,random
from betlab.fetch import kalshi as k, FetchError
import betlab.fetch as bf
S=sys.argv[1]; budget=float(sys.argv[2]); R=json.load(open(S+'/kall_in.json')); done=S+'/kall.json'
try: out=json.load(open(done))
except Exception: out={}
nz=lambda s: re.sub('[^A-Z]','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().upper())
def ticks(r):
    parts=r['name'].split(); suf=parts[-1].rstrip('.').upper() if parts[-1].rstrip('.').upper() in('JR','SR','II','III','IV') else ''; core=parts[:-1] if suf else parts
    b=f"{r['event']}-{r['team']}{nz(core[0])[:1]}{nz(''.join(core[1:]))}"; v=[f"{b}{r['jersey']}-{r['need']}"]
    if suf: v.append(f"{b}{suf}{r['jersey']}-{r['need']}")
    return v
by={}
for i,r in enumerate(R): by.setdefault(r['event'].split('-')[1][:7],[]).append((i,r))
t0=time.time()
def call(ts,a,b):
    u=k.url_for('/markets/candlesticks',{'market_tickers':','.join(ts),'start_ts':a,'end_ts':b,'period_interval':60})
    while time.time()-t0<budget:
        try: return bf.fetch_json(u,timeout=30)[0]
        except FetchError as x:
            c=getattr(x.__cause__,'code',None); h=getattr(x.__cause__,'headers',{}) or {}
            if c!=429: print('  error',c,str(x)[-60:]); return {}
            time.sleep(float(h.get('x-ratelimit-reset') or 3)+0.3+random.random())
    return None
for d,rs in by.items():
    if d in out: continue
    tk={t:i for i,r in rs for t in ticks(r)}; a=min(r['start'] for _,r in rs)-7200; b=max(r['start'] for _,r in rs)
    j=call(list(tk),a,b)
    if j is None: break
    got={}
    for m in j.get('markets',[]):
        t=m.get('market_ticker') or m.get('ticker'); i=tk.get(t); c=[z for z in m.get('candlesticks',[]) if z.get('end_period_ts',0)<=R[i]['start']+60] if i is not None else []
        if c:
            z=c[-1]; f=lambda q:float((z.get(q) or {}).get('close_dollars') or 'nan'); got[str(i)]=[t,f('yes_bid'),f('yes_ask'),z.get('end_period_ts'),z.get('open_interest_fp') or z.get('open_interest')]
    out[d]=got; json.dump(out,open(done,'w')); print(d,len(rs),'picks',len(got),'quotes','%.0fs'%(time.time()-t0),flush=True); time.sleep(2.5)
print('days done',len(out),'of',len(by))
