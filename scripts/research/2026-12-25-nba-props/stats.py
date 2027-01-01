import numpy as np, json, os
HERE=os.path.dirname(os.path.abspath(__file__))
COL=dict(season=0,game=1,ath=2,mkt=3,act=4,ol=5,oo=6,ou=7,cl=8,co=9,cu=10,pre=11)
NAME={1:'points',2:'assists',3:'rebounds',4:'threes',5:'steals',6:'blocks',87:'pts+ast',88:'pts+reb',89:'reb+ast',90:'pts+reb+ast'}
def devig(o1,o2):
    """power method: q1^k + q2^k = 1; returns the no-vig chance of side 1"""
    q1,q2=1/o1,1/o2; lo=np.ones_like(q1)*0.5; hi=np.ones_like(q1)*3.0
    for _ in range(50):
        k=(lo+hi)/2; s=q1**k+q2**k; up=s>1; lo=np.where(up,k,lo); hi=np.where(up,hi,k)
    return q1**k
def roi(ret,game):
    """mean return per $1 with its standard error clustered by game"""
    ret=np.asarray(ret,float); n=len(ret)
    if n==0: return np.nan,np.nan,0
    m=ret.mean(); u,inv=np.unique(game,return_inverse=True); s=np.bincount(inv,weights=ret-m)
    return m,np.sqrt((s**2).sum())/n,n
def fmt(r): m,se,n=r; return f'{100*m:+6.1f}% ±{196*se:4.1f} (n={n}, t {m/se:+.1f})' if n else 'none'
def load(): return np.load(HERE+'/lines.npy')
