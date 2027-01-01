import json,glob,collections,re,sys,math,unicodedata
import numpy as np
S=sys.argv[1]
nz=lambda s: re.sub(r'[^a-z0-9 ]','',unicodedata.normalize('NFKD',s).encode('ascii','ignore').decode().lower()).strip()
sb=collections.defaultdict(list)
for f in glob.glob(S+'/audit/sb/*.json'):
    try: d=json.load(open(f))
    except Exception: continue
    lg=f.split('/')[-1].split('-')[0]
    for g in d.get('games',d) if isinstance(d,dict) else d:
        if g.get('completed'): sb[lg].append(g)
def find(lg,game,start):
    a,h=[nz(x) for x in game.split(' @ ')]
    c=[g for g in sb[lg] if g['date'][:16]==start[:16]] or [g for g in sb[lg] if g['date'][:10]==start[:10]]
    ok=[g for g in c if a in nz(g['away']['name']) and h in nz(g['home']['name'])]
    if len(ok)>1: ok=[g for g in ok if nz(g['away']['name']).startswith(a) and nz(g['home']['name']).startswith(h)] or ok
    return ok[0] if ok else None
rows=[]; miss=collections.Counter()
for f in sorted(glob.glob(S+'/dogs/lines/lines/*.json')):
    d=json.load(open(f))
    for r in d['rows']:
        r=dict(r,date=d['date'])
        if r['res'] is None and r['date']>='2026-12-02':
            g=find(r['lg'],r['game'],r['start'])
            if not g: miss[r['lg']]+=1; continue
            a,h=g['away']['score'],g['home']['score']
            if r['market']=='moneyline': m=(a-h) if r['side']=='away' else (h-a)
            elif r['market']=='spread': m=((a-h) if r['side']=='away' else (h-a))+r['line']
            else: m=(a+h-r['line'])*(1 if r['side']=='over' else -1)
            r['res']=0 if m==0 else (1 if m>0 else -1)
        if r['res'] is None: miss['nores']+=1; continue
        rows.append(r)
print('graded lines',len(rows),'not matched',dict(miss))
json.dump(rows,open(S+'/audit/rows.json','w'))
dec=lambda p:(lambda a:1+a/100 if a>0 else 1-100/a)(100.0 if str(p).lower() in('even','ev') else float(p))
# keep one row per game+market+line: the side the exchange makes the favourite
best={}
for r in rows:
    if r['res']==0 or not r.get('p_mid'): continue
    k=(r['lg'],r['game'],r['start'],r['market'],abs(r['line']) if r['line'] is not None else None)
    q=dict(r); 
    if q['p_mid']<0.5: q['p_mid']=1-q['p_mid']; q['res']=-q['res']; q['flip']=True
    if k not in best: best[k]=q
R=list(best.values()); print('one side per line',len(R))
def cal(R,edges):
    for lo,hi in zip(edges,edges[1:]):
        x=[(r['p_mid'],r['res']==1) for r in R if lo<=r['p_mid']<hi]
        if len(x)<30: continue
        p=np.array(x,float); e=p[:,0].mean(); w=p[:,1].mean(); se=math.sqrt((p[:,0]*(1-p[:,0])).sum())/len(p)
        print(f'   said {100*e:5.1f}%  won {100*w:5.1f}%  n={len(p):5d}  gap {100*(w-e):+5.1f} pts  z={(w-e)/se:+.1f}')
E1=[.5,.525,.55,.6,.65,.7,.8,.9,1.01]
print('ALL'); cal(R,E1)
for lg in ('nba','nfl','ncaaf','nhl'): print(lg); cal([r for r in R if r['lg']==lg],[.5,.55,.6,.7,.8,1.01])
for m in ('moneyline','spread','total'): 
    x=[r for r in R if r['market']==m]; w=sum(r['res']==1 for r in x); e=sum(r['p_mid'] for r in x); v=sum(r['p_mid']*(1-r['p_mid']) for r in x)
    print(m,len(x),'expected wins %.0f, actual %d, z %+.1f'%(e,w,(w-e)/math.sqrt(v)))
# over/under and dog/fav tilt at the exchange price
o=[r for r in rows if r['market']=='total' and r['res']!=0 and r['side']=='over']
print('overs: said %.1f%% won %.1f%% n=%d'%(100*np.mean([r['p_mid'] for r in o]),100*np.mean([r['res']==1 for r in o]),len(o)))
# is the exchange sharper than DraftKings' own no-vig price? pair both sides of a line
by=collections.defaultdict(dict)
for r in rows: by[(r['lg'],r['game'],r['start'],r['market'],abs(r['line']) if r['line'] is not None else None)][r['side']]=r
L=[]
for k,v in by.items():
    if len(v)!=2: continue
    a,b=v.values()
    if a['res']==0: continue
    da,db=1/dec(a['price']),1/dec(b['price']); L.append((a['p_mid'],da/(da+db),a['res']==1,k[0],k[3]))
if L:
    P=np.array([(x[0],x[1],x[2]) for x in L],float); ll=lambda p,y:-(y*np.log(p)+(1-y)*np.log(1-p))
    d=ll(P[:,1],P[:,2])-ll(P[:,0],P[:,2]); print('pairs',len(P),'log-loss exchange %.4f, DraftKings no-vig %.4f, t %+.1f (positive = exchange better)'%(ll(P[:,0],P[:,2]).mean(),ll(P[:,1],P[:,2]).mean(),d.mean()/(d.std()/math.sqrt(len(d)))))
