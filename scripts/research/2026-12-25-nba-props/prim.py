from mdl import *
import sys,time
lab,part,n=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]); names,M,me=tab(lab); s=me['season']; y=me['y']; p=M[:,names.index('p')].astype(float)
cols=use(names,late=lab=='close'); old=s<2027; d0=me['day'][~old].min(); wk=np.where(old,-1,((me['day']-np.floor(d0))//7).astype(int)); weeks=sorted(set(wk[~old]))
out=np.full((len(y),3),np.nan)
if part==0:
    f=fit_a(M[old],y[old],p[old],names); out[~old,2]=f(M[~old],p[~old])
for w in weeks:
    b=wk==w; a=old|((wk>=0)&(wk<w))
    # a game counts as past only if it finished before the test week began
    if part==0: out[b,0]=fit_a(M[a],y[a],p[a],names)(M[b],p[b])
    if w%n==part: out[b,1]=fit_b(M[a],y[a],p[a],cols,names,it=150,lr=.03,leaf=7,msl=1000,l2=50)(M[b],p[b])
np.save(f'pred_{lab}_{part}.npy',out)
