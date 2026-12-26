from mdl import *
import sys
lab=sys.argv[1]; names,M,me=tab(lab); P=np.full((len(me['y']),3),np.nan)
for k in range(4):
    q=np.load(f'pred_{lab}_{k}.npy'); P=np.where(np.isfinite(q),q,P)
b=me['season']==2027; m={k:v[b] for k,v in me.items()}; Q=P[b]; Mb=M[b]; p=Mb[:,names.index('p')].astype(float); np.save(f'pred_{lab}.npy',P)
rest=Mb[:,names.index('rest')]; mk=Mb[:,names.index('mkt')].astype(int); print(f'== DraftKings {lab} prices, this season: {b.sum()} lines, {len(set(m["game"]))} games; missing predictions {np.isnan(Q).sum(0)}')
def line(nm,ph,bar,k=None):
    ix,side,ev,ret,pr=bets(ph,m,bar,k); r=roi(ret[ix],m['game'][ix]); cv,cg=close_value(ix,side,pr,m); c=roi(cv,cg)
    print(f'  {nm:34s} bar {100*bar:.0f}%: {fmt(r)}  overs {100*side[ix].mean():.0f}%  claimed {100*ev[ix].mean():.1f}%'+(f'  worth at the close {100*c[0]:+.1f}% (t {c[0]/c[1]:+.1f})' if lab=='open' else ''))
A,B,A0=Q[:,0],Q[:,1],Q[:,2]
for nm,ph in (('logistic',A),('boosting',B),('average',(A+B)/2),('logistic, ESPN BET only',A0)):
    d=ll(p,m['y'])-ll(ph,m['y']); r=roi(d,m['game']); print(f' {nm}: log-loss gain {1e4*r[0]:.1f}e-4 (t {r[0]/r[1]:+.1f})')
    for bar in (0,.02,.04,.06,.08): line(nm,ph,bar)
if lab=='open':
    print(' robustness of the primary'); line('no back-to-backs',A,.04,rest>1.5); mid=np.median(m['day']); line('first half',A,.04,m['day']<=mid); line('second half',A,.04,m['day']>mid)
    print(' by market (logistic, 4%)')
    for t in NAME: line(NAME[t],A,.04,mk==t)
