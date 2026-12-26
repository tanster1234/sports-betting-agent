"""What do the picks have in common? Plain descriptions of the lines the model bets against, this season."""
from mc import *
names,M,me=data(); P=np.load('predc.npy')[:,0]; b=np.where(me['season']==2027)[0]; m={k:v[b] for k,v in me.items()}; f={n:M[b][:,i].astype(float) for i,n in enumerate(names)}; mk=np.round(f['mkt']).astype(int); cal=corr_fit(lambda mc:mc['season']<2027); q=fairclose(me,np.round(M[:,names.index('mkt')]).astype(int),cal)[b]
ix,side,ev,ret,pr=bets(P[b],m,.02); un=ix[~side[ix]]; al=np.arange(len(mk))
def d(n,v): print(f'  {n:62s} picks (unders) {np.nanmean(v[un]):7.2f}   all lines {np.nanmean(v):7.2f}')
d('opening line over his long-run average (ratio)',m['line']/np.maximum(m['e30'],.5)); d('opener minus his last closing line, in sd',-f['zprev1']); d('opener minus projection, in sd',-f['zproj']); d('... after opponent and pace',-f['zprojopp']); d('price of the under (decimal)',m['ou']); d('no-vig chance of the over at the open',f['p']); d('share of last 10 games over this line',f['h10']+f['p']); d('expected minutes',f['m10']); d('opponent allows this stat (1 = average)',f['oppw']); d('home',f['home']); d('regular teammate minutes missing last game',f['lag'])
import collections
c=collections.Counter(NAME[x] for x in mk[ix]); n=collections.Counter(NAME[x] for x in mk); print('  market mix of picks:',{k:f'{100*v/len(ix):.0f}%' for k,v in c.most_common()}); 
pr_=m['ou'][un]; 
for lo,hi in ((1.4,1.75),(1.75,1.87),(1.87,1.95),(1.95,2.05),(2.05,3.1)):
    k=(pr[ix]>=lo)&(pr[ix]<hi); 
    if k.sum()>20: print(f'  picks priced {lo}-{hi}: {fmt(roi(ret[ix][k],m["game"][ix][k]))} close {100*np.nanmean((np.where(side[ix],q[ix],1-q[ix])*pr[ix]-1)[k]):+.1f}%')
# by month and by day: is it one hot week?
import datetime as dt
mo=np.array([dt.datetime.fromtimestamp(x*86400-5*3600,dt.timezone.utc).strftime('%Y-%m-%d') for x in m['day'][ix]])
for w in ('2026-10','2026-11','2026-12'):
    k=np.array([x.startswith(w) for x in mo]); print('  ',w,fmt(roi(ret[ix][k],m['game'][ix][k])),'close %+.1f%%'%(100*np.nanmean((np.where(side[ix],q[ix],1-q[ix])*pr[ix]-1)[k])))
days=sorted(set(mo)); pl=np.array([ret[ix][mo==x].sum() for x in days]); print('  days',len(days),'winning days %.0f%%'%(100*np.mean(pl>0)),'worst day %.1f units, best %.1f, worst running fall %.1f units of 1 on each bet'%(pl.min(),pl.max(),(np.maximum.accumulate(np.r_[0,pl.cumsum()])-np.r_[0,pl.cumsum()]).max()))
