from stats import *
from sklearn.ensemble import HistGradientBoostingRegressor as HGB
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from scipy.stats import norm
LATE=['now','nowp','newo','back','startnow']         # only known just before the start
MATCH=['oppw','o3a','ofta','ofga','opp3r','oppftr','ostl','zprojopp','pace']   # opponent and style
SMALL=['logit','zproj','zprojopp','z10','z30','z3','h20','zcross','lag','lagp','mtrend','home','aspr','ittrel']
def tab(lab):
    d=np.load(HERE+f'/t_{lab}.npz'); names=list(d['names']); return names,d['M'],{k[2:]:d[k] for k in d.files if k.startswith('m_')}
def use(names,late=False,drop=()): return [i for i,n in enumerate(names) if (late or n not in LATE) and n not in drop]
def fit_b(M,y,p,cols,names,it=250,lr=.03,leaf=15,msl=400,l2=20,seed=0):
    cat=[cols.index(names.index('mkt'))]; m=HGB(max_iter=it,learning_rate=lr,max_leaf_nodes=leaf,min_samples_leaf=msl,l2_regularization=l2,random_state=seed,early_stopping=False)
    Z=M[:,cols].copy(); Z[:,np.isnan(Z).all(0)]=0; m.fit(Z,y-p); return lambda Q,q: np.clip(q+m.predict(Q[:,cols]),.02,.98)
def fit_a(M,y,p,names,extra=()):
    c=[names.index(n) for n in SMALL if n in names]; fx=lambda Q:np.clip(np.nan_to_num(Q[:,c],nan=0.),-6,40)
    sc=StandardScaler().fit(fx(M)); m=LogisticRegression(C=.05,max_iter=300).fit(sc.transform(fx(M)),y); return lambda Q,q:m.predict_proba(sc.transform(fx(Q)))[:,1]
def bets(ph,me,bar,k=None,one=True):
    """best side of each line; at most one line per player and game (the best value)"""
    eo=ph*me['oo']-1; eu=(1-ph)*me['ou']-1; side=eo>=eu; ev=np.where(side,eo,eu); price=np.where(side,me['oo'],me['ou']); win=np.where(side,me['y'],1-me['y'])
    ix=np.where((ev>=bar)&(k if k is not None else True))[0]
    if one and len(ix):
        ix=ix[np.argsort(-ev[ix],kind='stable')]; q=me['game'][ix]*1e8+me['ath'][ix]; _,f=np.unique(q,return_index=True); ix=ix[np.sort(f)]
    return ix,side,ev,win*price-1,price
def close_value(ix,side,price,me):
    """value of the bet at the book's own no-vig closing price (same line, or moved with the usual spread of results)"""
    ok=np.isfinite(me['cl'][ix]); j=ix[ok]; pc=devig(me['co'][j],me['cu'][j]); muc=me['cl'][j]+norm.ppf(pc)*me['sd'][j]; po=norm.cdf((muc-me['line'][j])/me['sd'][j])
    ps=np.where(side[j],po,1-po); return ps*price[j]-1,me['game'][j]
ll=lambda p,y:-(y*np.log(p)+(1-y)*np.log(1-p))
