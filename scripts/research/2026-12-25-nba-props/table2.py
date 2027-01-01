"""Extra features for opening lines: the player's earlier closing lines, and how the rest of the slate's lines sit."""
from mdl import *
import collections
names,M,me=tab('open'); F=np.load(HERE+'/feats.npz'); key={(int(g),int(a)):i for i,(g,a) in enumerate(zip(F['gid'],F['ath']))}
mk=M[:,names.index('mkt')].astype(int); n=len(mk); zp=M[:,names.index('zprojopp')].astype(float); sd=me['sd']; mu=me['mu']; i=np.array([key[(int(g),int(a))] for g,a in zip(me['game'],me['ath'])]); team=F['team'][i]; opp=F['opp'][i]
ok=np.isfinite(me['cl']); muc=np.full(n,np.nan); pc=devig(me['co'][ok],me['cu'][ok]); muc[ok]=me['cl'][ok]+norm.ppf(pc)*sd[ok]
hist=collections.defaultdict(list); o=np.argsort(me['day'],kind='stable'); P1=np.full(n,np.nan); P3=np.full(n,np.nan); PD=np.full(n,np.nan); PO=np.full(n,np.nan); PN=np.zeros(n)
for j in o:
    h=hist[(me['ath'][j],mk[j],me['season'][j])]
    if h:
        P1[j]=(h[-1][0]-mu[j])/sd[j]; P3[j]=(np.mean([x[0] for x in h[-3:]])-mu[j])/sd[j]; P5=np.mean([x[0] for x in h[-8:]]); PD[j]=me['day'][j]-h[-1][1]; PN[j]=len(h); PO[j]=(P5-mu[j])/sd[j]
    if np.isfinite(muc[j]): h.append((muc[j],me['day'][j]))
g1=collections.defaultdict(list); 
for j in range(n):
    if np.isfinite(zp[j]): g1[(me['game'][j],team[j],mk[j])].append(j)
ZT=np.full(n,np.nan); ZO=np.full(n,np.nan); ZTp=np.full(n,np.nan); NT=np.zeros(n)
sz={k:(sum(zp[v]),len(v),np.nansum(P3[v]),np.isfinite(P3[v]).sum()) for k,v in g1.items()}
for j in range(n):
    a=sz.get((me['game'][j],team[j],mk[j])); b=sz.get((me['game'][j],opp[j],mk[j])); own=np.isfinite(zp[j])
    if a and a[1]-own>0: ZT[j]=(a[0]-(zp[j] if own else 0))/(a[1]-own); NT[j]=a[1]
    if a:
        q=np.isfinite(P3[j]); 
        if a[3]-q>0: ZTp[j]=(a[2]-(P3[j] if q else 0))/(a[3]-q)
    if b: ZO[j]=b[0]/b[1]
X=np.column_stack([P1,P3,PO,np.minimum(PD,30),np.minimum(PN,20),ZT,ZTp,ZO,NT]).astype(np.float32)
np.savez(HERE+'/t2_open.npz',names=np.array(['zprev1','zprev3','zprev8','prevdays','nprev','zteam','zteamprev','zopp','nteam']),M=X,muc=muc)
for q in (2024,2025,2026,2027):
    k=(me['season']==q)&ok; mv=(muc-mu)[k]/sd[k]; print(q,'open-to-close move: size %.3f sd'%np.sqrt(np.mean(mv**2)),{nm:round(float(np.corrcoef(np.nan_to_num(v[k]),mv)[0,1]),3) for nm,v in (('zprev1',P1),('zprev3',P3),('zprev8',PO),('zproj',M[:,names.index('zproj')]),('zprojopp',zp),('zteam',ZT),('zcross',M[:,names.index('zcross')]))})
