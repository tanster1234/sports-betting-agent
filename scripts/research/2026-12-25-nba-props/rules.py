from mdl import *
R={}
def go(lab):
    n,M,m=tab(lab); f={k:M[:,i].astype(float) for i,k in enumerate(n)}; dk=m['season']==2027; mk=f['mkt'].astype(int); raw10=f['h10']+f['p']; O=m['y']*m['oo']-1; U=(1-m['y'])*m['ou']-1
    hi=np.zeros(len(mk),bool); lo=hi.copy(); t3=hi.copy()
    for s in (2024,2025,2026,2027):
        for t in NAME:
            k=(m['season']==s)&(mk==t)
            if k.sum()>200: a,b=np.nanquantile(f['oppw'][k],[.2,.8]); lo|=k&(f['oppw']<=a); hi|=k&(f['oppw']>=b)
        k=(m['season']==s)&(mk==4); t3|=k&(f['o3a']>=np.nanquantile(f['o3a'][k],.8))
    e=np.maximum(m['e30'],.2); L=m['line']; res={}
    def add(nm,ret,k): res[nm]=[fmt(roi(ret[k&d],m['game'][k&d])) for d in (~dk,dk)]
    al=np.ones(len(mk),bool); add('a every under',U,al)
    big=np.isin(mk,(1,87,88,90)); add('b under, line 15%+ above his average',U,(L>=1.15*e)&(f['ng']>=15)); add('c over, line 15%+ below his average',O,(L<=.85*e)&(f['ng']>=15))
    if lab=='close':
        ok=np.isfinite(m['ol'])
        oo_,ou_=load_open(m); po=np.full(len(mk),np.nan); g=np.isfinite(oo_)&np.isfinite(ou_); po[g]=devig(oo_[g],ou_[g]); muo=m['ol']+norm.ppf(po)*m['sd']; mv=(m['mu']-muo)/m['sd']; up=mv>.1; dn=mv<-.1
        add('d follow the line move',np.where(up,O,U),up|dn); add('e fade the line move',np.where(up,U,O),up|dn); add('h over, regular teammate out tonight',O,f['now']>=28); add('  same, only if he played last game',O,f['newo']>=28)
    add('f under on back-to-backs',U,f['rest']<1.4)
    add('g over vs soft defence for that stat',O,hi); add('g under vs tough defence for that stat',U,lo)
    add('i over, beat this line 8+ of last 10',O,(raw10>=.8)&(f['ng']>=10)); add('j under, missed it 8+ of last 10',U,(raw10<=.2)&(f['ng']>=10)); add('k threes: over vs teams allowing most 3s',O,t3)
    print(f'== at the {lab}:  {"rule":38s} {"ESPN BET 2023-25":38s} DraftKings this season')
    for k,v in res.items(): print(f'   {k:40s} {v[0]:38s} {v[1]}')
def load_open(m):
    A=load(); d={(a[1],a[2],a[3]):(a[6],a[7]) for a in A}; n,M,_=tab('close'); mk=M[:,n.index('mkt')]; z=np.array([d.get((g,a,t),(np.nan,np.nan)) for g,a,t in zip(m['game'],m['ath'],np.round(mk))]); return z[:,0],z[:,1]
go('open'); go('close')
