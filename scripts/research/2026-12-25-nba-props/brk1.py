"""Closing value again, with the closing price corrected for its own known tilt (fitted on the older seasons only)."""
from mdl import *
names,M,me=tab('open'); P=np.load('pred_open.npy'); nc,Mc,mc=tab('close')
pc=Mc[:,nc.index('p')].astype(float); mk=Mc[:,nc.index('mkt')].astype(int); old=mc['season']<2027
def fx(p,m): 
    l=np.log(p/(1-p)); return np.column_stack([l]+[(m==t)*1. for t in NAME])
cal=LogisticRegression(C=10,max_iter=500).fit(fx(pc[old],mk[old]),mc['y'][old]); print('closing price correction (older seasons): slope %.3f, tilt %s'%(cal.coef_[0][0],{NAME[t]:round(float(c+cal.intercept_[0]),3) for t,c in zip(NAME,cal.coef_[0][1:])}))
k=~old; q=cal.predict_proba(fx(pc[k],mk[k]))[:,1]; d=ll(pc[k],mc['y'][k])-ll(q,mc['y'][k]); r=roi(d,mc['game'][k]); print('does the correction hold this season? log-loss gain %.1fe-4 (t %+.1f)'%(1e4*r[0],r[0]/r[1]))
def value(ix,side,price,m,mk_):
    ok=np.isfinite(m['cl'][ix]); j=ix[ok]; p=cal.predict_proba(fx(devig(m['co'][j],m['cu'][j]),mk_[j]))[:,1]
    mu=m['cl'][j]+norm.ppf(p)*m['sd'][j]; po=norm.cdf((mu-m['line'][j])/m['sd'][j]); ps=np.where(side[j],po,1-po); return ps*price[j]-1,m['game'][j],np.where(m['cl'][j]==m['line'][j],0,np.where((m['cl'][j]>m['line'][j])==side[j],1,-1))
b=me['season']==2027; m={a:v[b] for a,v in me.items()}; mk2=M[b][:,names.index('mkt')].astype(int); Q=P[b]
for nm,ph in (('logistic',Q[:,0]),('boosting',Q[:,1]),('average',(Q[:,0]+Q[:,1])/2)):
    for bar in (0,.02,.04,.06):
        ix,side,ev,ret,pr=bets(ph,m,bar); v,g,mv=value(ix,side,pr,m,mk2); r=roi(v,g); print(f'{nm:9s} bar {100*bar:.0f}%: return {fmt(roi(ret[ix],m["game"][ix]))} | value at the corrected close {100*r[0]:+.1f}% (t {r[0]/r[1]:+.1f}) | line number moved our way {100*np.mean(mv==1):.0f}%, against {100*np.mean(mv==-1):.0f}%')
allu=np.arange(len(m['y'])); v,g,mv=value(allu,np.zeros(len(allu),bool),m['ou'],m,mk2); r=roi(v,g); print('every under at the open, value at the corrected close %.1f%%'%(100*r[0]))
v,g,mv=value(allu,np.ones(len(allu),bool),m['oo'],m,mk2); r=roi(v,g); print('every over %.1f%%'%(100*r[0]))
