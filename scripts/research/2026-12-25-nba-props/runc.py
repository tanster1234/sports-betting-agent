from mc import *
import sys
part,n=int(sys.argv[1]),int(sys.argv[2]); names,M,me=data(); s=me['season']; p=M[:,names.index('p')].astype(float); mk=np.round(M[:,names.index('mkt')]).astype(int); cols=use(names)
old=s<2027; wk=np.where(old,-1,((me['day']-np.floor(me['day'][~old].min()))//7).astype(int)); cal=corr_fit(lambda mc:mc['season']<2027); q=fairclose(me,mk,cal); out=np.full((len(p),2),np.nan)
jobs=[('w',w) for w in sorted(set(wk[~old]))]+[('old',0)]
for j,(k,w) in enumerate(jobs):
    if j%n!=part: continue
    if k=='w': a=old|((wk>=0)&(wk<w)); b=wk==w; out[b,0]=fit_c(M[a],q[a],p[a],cols,names,**GR[1])(M[b],p[b])
    else: out[~old,1]=fit_c(M[old],q[old],p[old],cols,names,**GR[1])(M[~old],p[~old])
np.save(f'predc_{part}.npy',out)
