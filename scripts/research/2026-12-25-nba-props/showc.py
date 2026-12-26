from mc import *
names,M,me=data(); P=np.full((len(me['y']),2),np.nan)
for k in range(4): q=np.load(f'predc_{k}.npy'); P=np.where(np.isfinite(q),q,P)
np.save('predc.npy',P); mk=np.round(M[:,names.index('mkt')]).astype(int); cal=corr_fit(lambda mc:mc['season']<2027); qa=fairclose(me,mk,cal); b=me['season']==2027; m={k:v[b] for k,v in me.items()}; Q=P[b]; q=qa[b]; Mb=M[b]; p=Mb[:,names.index('p')].astype(float); t=mk[b]; rest=Mb[:,names.index('rest')]
def line(nm,ph,bar,k=None):
    ix,side,ev,ret,pr=bets(ph,m,bar,k)
    if len(ix)<5: return
    r=roi(ret[ix],m['game'][ix]); v=valc(ix,side,pr,q,m); print(f'  {nm:30s} {100*bar:.0f}%: {fmt(r)}  claimed {100*ev[ix].mean():.1f}%  worth at the corrected close {100*v[0]:+.1f}% (t {v[0]/v[1]:+.1f})  overs {100*side[ix].mean():.0f}%  bets a day {len(ix)/len(set(np.floor(m["day"]-.4))):.1f}')
print('DraftKings opening prices this season, Model C')
for nm,ph in (('weekly refit',Q[:,0]),('older seasons only',Q[:,1])):
    o=np.isfinite(q); r2=1-np.mean((q-ph)[o]**2)/np.mean((q-p-np.mean((q-p)[o]))[o]**2); d=ll(p,m['y'])-ll(ph,m['y']); r=roi(d,m['game']); print(f' {nm}: explains {100*r2:.1f}% of the move; log-loss gain on results {1e4*r[0]:.1f}e-4 (t {r[0]/r[1]:+.1f})')
    for bar in (0,.01,.02,.03,.04,.06): line(nm,ph,bar)
A=Q[:,0]; print(' checks at the 2% bar'); line('no back-to-backs',A,.02,rest>1.5); mid=np.median(m['day']); line('first half',A,.02,m['day']<=mid); line('second half',A,.02,m['day']>mid)
for x in NAME: line(NAME[x],A,.02,t==x)
pa=np.load('pred_open.npy')[b]; print(' with the first model: both must like the bet'); 
both=np.where((A>p)==(pa[:,0]>p),(A+pa[:,0])/2,p); line('average of C and logistic',(A+pa[:,0])/2,.02); line('average of C and logistic',(A+pa[:,0])/2,.04)
