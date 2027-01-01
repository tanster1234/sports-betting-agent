from mdl import *
def corr_fit(k):
    """closing-price correction (tilt by market) fitted on the closing lines selected by k(meta)"""
    nc,Mc,mc=tab('close'); pc=Mc[:,nc.index('p')].astype(float); mk=np.round(Mc[:,nc.index('mkt')]).astype(int); s=k(mc)
    fx=lambda p,m: np.column_stack([np.log(p/(1-p))]+[(m==t)*1. for t in NAME]); c=LogisticRegression(C=10,max_iter=500).fit(fx(pc[s],mk[s]),mc['y'][s]); return lambda p,m:c.predict_proba(fx(p,m))[:,1]
def data():
    names,M,me=tab('open'); d=np.load(HERE+'/t2_open.npz'); names=names+list(d['names']); M=np.column_stack([M,d['M']]); return names,M,me
def fairclose(me,mk,cal):
    q=np.full(len(mk),np.nan); ok=np.isfinite(me['cl']); p=cal(devig(me['co'][ok],me['cu'][ok]),mk[ok]); mu=me['cl'][ok]+norm.ppf(p)*me['sd'][ok]; q[ok]=norm.cdf((mu-me['line'][ok])/me['sd'][ok]); return q
def fit_c(M,q,p,cols,names,it,lr,leaf,msl,l2,seed=0):
    k=np.isfinite(q)&(abs(q-p)<.2); Z=M[k][:,cols].copy(); Z[:,np.isnan(Z).all(0)]=0; m=HGB(max_iter=it,learning_rate=lr,max_leaf_nodes=leaf,min_samples_leaf=msl,l2_regularization=l2,random_state=seed,early_stopping=False,categorical_features=[cols.index(names.index('mkt'))]).fit(Z,(q-p)[k])
    return lambda Q,p0: np.clip(p0+m.predict(Q[:,cols]),.02,.98)
GR=[dict(it=200,lr=.05,leaf=15,msl=300,l2=20),dict(it=400,lr=.05,leaf=31,msl=200,l2=20),dict(it=800,lr=.05,leaf=31,msl=200,l2=20),dict(it=600,lr=.05,leaf=63,msl=100,l2=20)]
def valc(ix,side,price,q,m): 
    j=ix[np.isfinite(q[ix])]; ps=np.where(side[j],q[j],1-q[j]); return roi(ps*price[j]-1,m['game'][j])
