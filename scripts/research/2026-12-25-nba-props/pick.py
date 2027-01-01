from mdl import *
import sys,time
lab,g=sys.argv[1],int(sys.argv[2]); names,M,me=tab(lab); s=me['season']; y=me['y']; p=M[:,names.index('p')].astype(float); t0=time.time()
GRID=[dict(it=150,lr=.03,leaf=7,msl=1000,l2=50),dict(it=250,lr=.03,leaf=15,msl=400,l2=20),dict(it=400,lr=.03,leaf=15,msl=1000,l2=50),dict(it=400,lr=.03,leaf=31,msl=400,l2=20)]
cols=use(names,late=lab=='close')
for tr,te in (((2024,),2025),((2024,2025),2026)):
    a=np.isin(s,tr); b=s==te; m2={k:v[b] for k,v in me.items()}
    if g<4: f=fit_b(M[a],y[a],p[a],cols,names,**GRID[g]); nm=f'boost{g} {GRID[g]}'
    else: f=fit_a(M[a],y[a],p[a],names); nm='logistic'
    ph=f(M[b],p[b]); d=ll(p[b],y[b])-ll(ph,y[b]); r=roi(d,m2['game'])
    print(f'{lab} {nm} train {tr} test {te}: log-loss gain {1e4*r[0]:.1f}e-4 (t {r[0]/r[1]:.1f})',end=' | ')
    for bar in (0,.02,.04,.06,.08):
        ix,side,ev,ret,pr=bets(ph,m2,bar); print(f'{100*bar:.0f}%: {fmt(roi(ret[ix],m2["game"][ix]))}',end=' ; ')
    print('%.0fs'%(time.time()-t0))
