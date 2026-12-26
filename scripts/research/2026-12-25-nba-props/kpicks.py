"""Random sample of this season's model picks in single markets, with what is needed to find them on Kalshi."""
from mc import *
import json,datetime as dt
from common import box
bx=box(2027); names,M,me=data(); P=np.load('predc.npy')[:,0]; mk=np.round(M[:,names.index('mkt')]).astype(int); cal=corr_fit(lambda mc:mc['season']<2027); q=fairclose(me,mk,cal); b=np.where(me['season']==2027)[0]; m={k:v[b] for k,v in me.items()}
ix,side,ev,ret,pr=bets(P[b],m,.02); AB={'GS':'GSW','SA':'SAS','NY':'NYK','NO':'NOP','UTAH':'UTA','WSH':'WAS'}; SR={1:'KXNBAPTS',2:'KXNBAAST',3:'KXNBAREB',4:'KXNBA3PT'}; rows=[]
for j in ix:
    t=mk[b][j]; r=bx[(str(int(m['game'][j])),str(int(m['ath'][j])))]; s=dt.datetime.fromtimestamp(m['day'][j]*86400,dt.timezone.utc)
    if t not in SR or s<dt.datetime(2026,11,20,tzinfo=dt.timezone.utc): continue
    a,h=(r['team_abbreviation'],r['opponent_team_abbreviation']) if r['home_away']=='away' else (r['opponent_team_abbreviation'],r['team_abbreviation']); a,h=AB.get(a,a),AB.get(h,h)
    et=s-dt.timedelta(hours=5); rows.append(dict(event=f"{SR[t]}-{et:%y}{et:%b}".upper()+f"{et:%d}{a}{h}",series=SR[t],team=AB.get(r['team_abbreviation'],r['team_abbreviation']),name=r['athlete_display_name'],jersey=r['athlete_jersey'],need=int(m['line'][j]+.5),start=int(s.timestamp()),side='over' if side[j] else 'under',price=float(pr[j]),pdk=float(q[b][j]) if np.isfinite(q[b][j]) else None,won=bool(ret[j]>0),game=int(m['game'][j]),line=float(m['line'][j])))
rng=np.random.default_rng(11); ev_=sorted({r['event'] for r in rows}); pick=set(rng.permutation(ev_)[:75]); out=[r for r in rows if r['event'] in pick]; json.dump(out,open('ksample.json','w')); print(len(rows),'picks since Nov 20 in single markets;',len(out),'sampled in',len(pick),'events'); print(out[0])
