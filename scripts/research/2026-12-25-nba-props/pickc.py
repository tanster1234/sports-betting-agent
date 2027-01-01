from mc import *
import sys,time
t0=time.time(); g=int(sys.argv[1]); names,M,me=data(); s=me['season']; y=me['y']; p=M[:,names.index('p')].astype(float); mk=np.round(M[:,names.index('mkt')]).astype(int); cols=use(names)
for tr,te in (((2024,),2025),((2024,2025),2026)):
    a=np.isin(s,tr); b=s==te; cal=corr_fit(lambda mc:np.isin(mc['season'],tr)); q=fairclose(me,mk,cal); f=fit_c(M[a],q[a],p[a],cols,names,**GR[g]); m2={k:v[b] for k,v in me.items()}; ph=f(M[b],p[b]); qb=q[b]; o=np.isfinite(qb)
    r2=1-np.mean((qb-ph)[o]**2)/np.mean((qb-p[b]-np.mean((qb-p[b])[o]))[o]**2); d=ll(p[b],m2['y'])-ll(ph,m2['y']); r=roi(d,m2['game'])
    t=f'set{g} test {te}: explains {100*r2:.1f}% of the move, log-loss gain on results {1e4*r[0]:.1f}e-4 (t {r[0]/r[1]:.1f})'
    for bar in (0,.02,.04,.06):
        ix,side,ev,ret,pr=bets(ph,m2,bar); v=valc(ix,side,pr,qb,m2); t+=f' | {100*bar:.0f}%: {fmt(roi(ret[ix],m2["game"][ix]))} close {100*v[0]:+.1f}%'
    print(t,'%.0fs'%(time.time()-t0),flush=True)
