"""Download ESPN's saved NBA prop lines (all pages) for finished games; keep a compact copy per game."""
import json, gzip, urllib.request, urllib.error, sys, time, os, threading
from concurrent.futures import ThreadPoolExecutor
import pyarrow.parquet as pq
S=os.path.dirname(os.path.abspath(__file__))
H='/home/user/sportsdataverse/hoopr-nba-data/nba/schedules/parquet/nba_schedule_%d.parquet'
lock=threading.Lock(); done=[0,0,0]
def get(u):
    for k in range(5):
        r=urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0','Accept-Encoding':'gzip'})
        try:
            with urllib.request.urlopen(r,timeout=40) as f:
                b=f.read(); b=gzip.decompress(b) if f.headers.get('Content-Encoding')=='gzip' else b
                return json.loads(b)
        except urllib.error.HTTPError as e:
            if e.code==404: return None
            time.sleep(3*(k+1) if e.code!=429 else 20*(k+1))
        except Exception: time.sleep(2*(k+1))
    return 'fail'
def aid(x):
    r=(x.get('athlete') or {}).get('$ref','')
    return r.split('/athletes/')[-1].split('?')[0] if r else ''
def compact(x):
    o=x.get('odds') or {}; a=o.get('american') or {}; t=o.get('total') or {}
    side=[k for k in (x.get('current') or {}) if k!='target']; os_=[k for k in (x.get('open') or {}) if k!='target']
    return [x['type']['id'],x['type']['name'],aid(x),a.get('value'),t.get('value'),a.get('open'),t.get('open'),x.get('lastUpdated'),
            side[0] if side else '',os_[0] if os_ else '']
def job(j):
    y,s,i,p=j; fn=f'{S}/raw/{i}.json.gz'
    if os.path.exists(fn): return
    rows=[]; pg=1; pages=1; bad=False
    while pg<=pages:
        d=get(f'https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{i}/competitions/{i}/odds/{p}/propBets?limit=1000&page={pg}')
        if d=='fail': bad=True; break
        if d is None: break
        pages=d.get('pageCount') or 1; rows+= [compact(x) for x in d.get('items',[])]; pg+=1
    if bad:
        with lock: done[1]+=1
        return
    with gzip.open(fn,'wt') as f: json.dump({'season':y,'start':s,'id':i,'provider':p,'rows':rows},f)
    with lock:
        done[0]+=1; done[2]+=len(rows)
        if done[0]%200==0: print(done,time.strftime('%H:%M:%S'),flush=True)
if __name__=='__main__':
    want=[int(a) for a in sys.argv[1].split(',')]; jobs=[]
    for y in want:
        d=pq.read_table(H%y).to_pydict()
        for s,i,t in zip(d['start_date'],d['id'],d['type_id']):
            if not s or s>='2026-12-25T00:00Z': continue
            if y==2024 and s<'2023-12-01': continue
            if y==2026 and s>='2025-12-06': continue
            jobs.append((y,s,i,100 if y==2027 else 58))
    jobs.sort(key=lambda j:j[1]); print(len(jobs),'games',flush=True)
    with ThreadPoolExecutor(int(sys.argv[2]) if len(sys.argv)>2 else 5) as ex: list(ex.map(job,jobs))
    print('done',done,flush=True)
