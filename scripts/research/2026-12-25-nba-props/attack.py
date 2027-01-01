from mc import *
import sys
v=sys.argv[1]; names,M,me=data(); s=me['season']; p=M[:,names.index('p')].astype(float); mk=np.round(M[:,names.index('mkt')]).astype(int); old=s<2027; cal=corr_fit(lambda mc:mc['season']<2027); q=fairclose(me,mk,cal); b=~old; m={k:x[b] for k,x in me.items()}
SL=['zteam','zteamprev','zopp','nteam','zcross','ncross','tot','itt','ittrel','spr','aspr']; HI=['zprev1','zprev3','zprev8','prevdays','nprev']
if v in('full','noslate','noprev','nomatch','nocount'):
    drop=dict(full=(),noslate=SL,noprev=HI,nomatch=MATCH,nocount=['nteam','ncross'])[v]; ph=fit_c(M[old],q[old],p[old],use(names,drop=drop),names,**GR[1])(M[b],p[b])
elif v=='tilt':      # only the known tilt toward overs, nothing about the player
    c=corr_fit(lambda mc:mc['season']<2027); ph=c(p[b],mk[b])
elif v=='shuffle':   # break the link between players and their information inside each market: a sound pipeline must fall back to nothing
    rng=np.random.default_rng(1); M2=M.copy(); keep=[names.index(n) for n in ('p','logit','mkt','line','mu','margin')]
    for t in NAME:
        for w in (old,b): k=np.where((mk==t)&w)[0]; pr=rng.permutation(k); z=M[pr].copy(); z[:,keep]=M[k][:,keep]; M2[k]=z
    ph=fit_c(M2[old],q[old],p[old],use(names),names,**GR[1])(M2[b],p[b])
elif v=='dkonly':    # learn from DraftKings' first five weeks only, test on the rest
    wk=((me['day']-np.floor(me['day'][b].min()))//7); a=b&(wk<5); ph=np.full(len(p),np.nan); t=b&(wk>=5); ph[t]=fit_c(M[a],q[a],p[a],use(names),names,**GR[0])(M[t],p[t]); ph=np.where(np.isfinite(ph),ph,.5)[b]; p=p.copy()
    ok=t[b]
k0=ok if v=='dkonly' else None; d=ll(p[b],m['y'])-ll(ph,m['y']); r=roi(d if k0 is None else d[k0],m['game'] if k0 is None else m['game'][k0]); out=f'{v:9s} log-loss gain on results {1e4*r[0]:5.1f}e-4 (t {r[0]/r[1]:+.1f})'
for bar in (.02,.04):
    ix,side,ev,ret,pr=bets(ph,m,bar,k0)
    if len(ix)>9: x=valc(ix,side,pr,q[b],m); out+=f' | {100*bar:.0f}%: {fmt(roi(ret[ix],m["game"][ix]))} close {100*x[0]:+.1f}% (t {x[0]/x[1]:+.1f})'
    else: out+=f' | {100*bar:.0f}%: {len(ix)} bets'
print(out)
