"""Do opponent and style features add anything once the price is known? Same learners with and without them."""
from mdl import *
import sys
which=sys.argv[1]; names,M,me=tab('open'); s=me['season']; y=me['y']; p=M[:,names.index('p')].astype(float); out={}
for tr,te in (((2024,),2025),((2024,2025),2026),((2024,2025,2026),2027)):
    a=np.isin(s,tr); b=s==te; m2={k:v[b] for k,v in me.items()}
    if which=='a':
        import mdl; keep=list(mdl.SMALL); f1=fit_a(M[a],y[a],p[a],names)(M[b],p[b]); mdl.SMALL=[n for n in keep if n not in MATCH]; f0=fit_a(M[a],y[a],p[a],names)(M[b],p[b]); mdl.SMALL=keep
    else:
        K=dict(it=150,lr=.03,leaf=7,msl=1000,l2=50); f1=fit_b(M[a],y[a],p[a],use(names),names,**K)(M[b],p[b]); f0=fit_b(M[a],y[a],p[a],use(names,drop=MATCH),names,**K)(M[b],p[b])
    d=ll(f0,m2['y'])-ll(f1,m2['y']); r=roi(d,m2['game']); g1=roi(ll(p[b],m2['y'])-ll(f1,m2['y']),m2['game']); g0=roi(ll(p[b],m2['y'])-ll(f0,m2['y']),m2['game'])
    x=[fmt(roi(bets(f,m2,.04)[3][bets(f,m2,.04)[0]],m2['game'][bets(f,m2,.04)[0]])) for f in (f1,f0)]
    print(f'{"logistic" if which=="a" else "boosting"} test {te}: gain over the price with matchups {1e4*g1[0]:.1f}e-4, without {1e4*g0[0]:.1f}e-4; matchups add {1e4*r[0]:+.1f}e-4 (t {r[0]/r[1]:+.1f}) | 4% bets with {x[0]}, without {x[1]}')
