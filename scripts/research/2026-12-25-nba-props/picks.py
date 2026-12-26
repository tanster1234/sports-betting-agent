from mc import *
import json,datetime as dt,collections
from common import box,games,T
bx=box(2027); who={int(a):r['athlete_display_name'] for (g,a),r in bx.items()}; names,M,me=data(); P=np.load('predc.npy')[:,0]; mk=np.round(M[:,names.index('mkt')]).astype(int); cal=corr_fit(lambda mc:mc['season']<2027); q=fairclose(me,mk,cal); b=np.where(me['season']==2027)[0]; m={k:v[b] for k,v in me.items()}
ix,side,ev,ret,pr=bets(P[b],m,.02); am_=lambda o:f'{100*(o-1):+.0f}' if o>=2 else f'{-100/(o-1):.0f}'
print('median move size, picks: %.3f sd; same line number at the close %.0f%%; line changed by more than 1.5: %.1f%%'%(np.median(abs(m['cl'][ix]-m['line'][ix])/m['sd'][ix]),100*np.mean(m['cl'][ix]==m['line'][ix]),100*np.mean(abs(m['cl'][ix]-m['line'][ix])>1.5)))
v=np.where(side[ix],q[b][ix],1-q[b][ix])*pr[ix]-1; mv=np.where(side[ix],1,-1)*(m['cl'][ix]-m['line'][ix]); 
for nm,k in (('line number moved our way',mv>0),('same number',mv==0),('moved against us',mv<0)): print(f'  {nm:26s} {100*k.mean():.0f}% of picks: return {fmt(roi(ret[ix][k],m["game"][ix][k]))}, worth at the close {100*np.nanmean(v[k]):+.1f}%')
k=abs(mv)<=1; print('  without line changes over 1: return',fmt(roi(ret[ix][k],m['game'][ix][k])),'worth at the close %+.1f%%'%(100*np.nanmean(v[k])))
rng=np.random.default_rng(3); 
for j in rng.choice(ix,12,replace=False): d=dt.datetime.fromtimestamp((m['day'][j])*86400-5*3600,dt.timezone.utc); print(f"   {d:%b %d} {who[int(m['ath'][j])]:24s} {'over' if side[j] else 'under'} {m['line'][j]} {NAME[mk[b][j]]:12s} at {am_(pr[j]):>5s}  closed {m['cl'][j]} (over {am_(m['co'][j])}, under {am_(m['cu'][j])})  average {m['e30'][j]:.1f}  result {m['act'][j]:.0f} {'WON' if ret[j]>0 else 'lost'}")
# when was the last change made, for lines that finished changing before the start
up={}
for g in games({2027}):
    for r in g['rows']:
        if r[0] in T and r[2] and r[7] and r[7]<=g['start']: up[(int(g['id']),int(r[2]),int(r[0]))]=(r[7],g['start'])
h=collections.Counter(); 
for j in ix:
    if m['cl'][j]==m['line'][j] and m['co'][j]==m['oo'][j]: continue
    u=up.get((int(m['game'][j]),int(m['ath'][j]),int(mk[b][j])))
    if u:
        t=dt.datetime.strptime(u[0],'%Y-%m-%dT%H:%MZ')-dt.timedelta(hours=5); s0=dt.datetime.strptime(u[1],'%Y-%m-%dT%H:%MZ')-dt.timedelta(hours=5); h['before 8:20 AM on game day' if t<s0.replace(hour=8,minute=20) else 'after 8:20 AM']+=1
print('picks whose price moved, last change:',dict(h))
