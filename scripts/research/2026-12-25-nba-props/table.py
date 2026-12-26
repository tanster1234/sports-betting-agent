"""Join every prop line to the pre-game information. One feature table for opening lines, one for closing lines."""
from stats import *
from scipy.stats import norm
import pyarrow.parquet as pq, json
F=np.load(HERE+'/feats.npz'); A=load(); K=['minutes','points','assists','rebounds','threes','steals','blocks','fg3a','fga','fta','tov','oreb']
PARTS={1:[1],2:[2],3:[3],4:[4],5:[5],6:[6],87:[1,2],88:[1,3],89:[2,3],90:[1,3,2]}
key={(int(g),int(a)):i for i,(g,a) in enumerate(zip(F['gid'],F['ath']))}
idx=np.array([key.get((int(g),int(a)),-1) for g,a in zip(A[:,1],A[:,2])]); print('lines without a box row',(idx<0).sum())
A=A[idx>=0]; idx=idx[idx>=0]; mk=A[:,3].astype(int); X=F['X']; E=F['E']; prev=F['prev'][idx]
# game lines
gl={}; t=pq.read_table('/home/user/sportsdataverse/hoopr-nba-data/nba/betting_lines/closing_lines_odds_api.parquet').to_pydict()
for g,hp,ou in zip(t['game_id'],t['home_point'],t['over_under']): gl[int(g)]=((hp,ou),(hp,ou))
for g,v in json.load(open(HERE+'/gl2027.json')).items(): gl[int(g)]=(tuple(v['open']),tuple(v['close']))
nan=float('nan'); G=np.array([[x if x is not None else nan for w in gl.get(int(g),((nan,nan),(nan,nan))) for x in w] for g in A[:,1]],float)
# spread of results around the line, by market: variance = a*mean + b*mean^2, from the training seasons' closing lines
SD={}
for m in PARTS:
    k=(mk==m)&(A[:,0]<2027)&np.isfinite(A[:,8]); l=A[k,8]; r=(A[k,4]-l)**2; M=np.c_[l,l*l]; c,_,_,_=np.linalg.lstsq(M/np.maximum(l,.5)[:,None],r/np.maximum(l,.5),rcond=None); SD[m]=c
def sd(m,mu): 
    c=np.array([SD[i] for i in range(0)]) if 0 else None
    a=np.array([SD[x][0] for x in m]); b=np.array([SD[x][1] for x in m]); mu=np.maximum(mu,.3); return np.sqrt(np.maximum(a*mu+b*mu*mu,.15))
def summed(arr,m):
    out=np.zeros(len(m)); 
    for t,p in PARTS.items(): k=m==t; out[k]=arr[k][:,p].sum(1)
    return out
def build(L,O,U,gi):
    ok=np.isfinite(A[:,L]); a=A[ok]; i=idx[ok]; m=mk[ok]; p=devig(a[:,O],a[:,U]); line=a[:,L]; s=sd(m,line); mu=line+norm.ppf(p)*s
    e3,e10,e30=[summed(E[i][:,h],m) for h in range(3)]; m3,m10,m30=[E[i][:,h,0] for h in range(3)]
    mp=.35*m3+.4*m10+.25*m30; rate=(.6*e30/np.maximum(m30,3)+.4*e10/np.maximum(m10,3)); proj=mp*rate
    r=np.nan_to_num(F['opp_ratio'][i],nan=1.); w=np.zeros(len(m)); 
    for t,ps in PARTS.items():
        k=m==t; base=E[i][k][:,1][:,ps]; w[k]=(base*r[k][:,ps]).sum(1)/np.maximum(base.sum(1),1e-6)
    pc=np.nan_to_num(F['pace'][i],nan=1.); pro2=proj*w*pc
    pv=prev[ok]; hv=np.zeros((len(m),20)); 
    for t,ps in PARTS.items(): k=m==t; hv[k]=X[pv[k]][:,:,ps].sum(2)
    hv=np.where(pv>=0,hv,np.nan); over=np.where(np.isfinite(hv),hv>line[:,None],np.nan)
    with np.errstate(all='ignore'): h10=np.nanmean(over[:,:10],1); h20=np.nanmean(over,1); med=np.nanmedian(hv[:,:20],1)
    # same player's other lines: what they imply for this one
    im={}; 
    for g,at,t,v in zip(a[:,1],a[:,2],m,mu): im.setdefault((g,at),{})[t]=v
    cross=np.full(len(m),np.nan); ncross=np.zeros(len(m))
    R={1:[((88,1),(3,-1)),((87,1),(2,-1)),((90,1),(89,-1)),((90,1),(3,-1),(2,-1))],3:[((88,1),(1,-1)),((89,1),(2,-1)),((90,1),(87,-1)),((90,1),(1,-1),(2,-1))],
       2:[((87,1),(1,-1)),((89,1),(3,-1)),((90,1),(88,-1)),((90,1),(1,-1),(3,-1))],87:[((1,1),(2,1)),((90,1),(3,-1))],88:[((1,1),(3,1)),((90,1),(2,-1))],89:[((3,1),(2,1)),((90,1),(1,-1))],90:[((1,1),(3,1),(2,1)),((88,1),(2,1)),((87,1),(3,1)),((89,1),(1,1))]}
    for j,(g,at,t) in enumerate(zip(a[:,1],a[:,2],m)):
        d=im[(g,at)]; v=[sum(d[q]*c for q,c in f) for f in R.get(t,()) if all(q in d for q,_ in f)]
        if v: cross[j]=sum(v)/len(v); ncross[j]=len(v)
    home=F['home'][i]; spr=np.where(home,G[ok][:,gi],-G[ok][:,gi]); tot=G[ok][:,gi+1]; itt=tot/2-spr/2
    ot=F['opp_tot'][i]; z=lambda v:(v-mu)/s
    feat={'p':p,'logit':np.log(p/(1-p)),'mkt':m.astype(float),'line':line,'mu':mu,'margin':1/a[:,O]+1/a[:,U]-1,
      'z3':z(e3),'z10':z(e10),'z30':z(e30),'zproj':z(proj),'zprojopp':z(pro2),'zmed':z(med),'zcross':z(cross),'ncross':ncross,'h10':h10-p,'h20':h20-p,
      'mtrend':m3/np.maximum(m30,3)-1,'m10':m10,'since':np.minimum(F['since'][i],40),'ng':np.minimum(F['ng'][i],200),'ns':F['ns'][i],'st':F['st'][i],
      'home':home*1.,'rest':np.minimum(F['rest'][i],8),'orest':np.minimum(F['orest'][i],8),'lag':F['lag'][i],'lagp':F['lagp'][i],
      'spr':spr,'aspr':abs(spr),'tot':tot,'itt':itt,'ittrel':itt/np.maximum(F['tpts'][i],80),
      'oppw':w,'pace':pc,'o3a':ot[:,7],'ofta':ot[:,9],'ofga':ot[:,8],'opp3r':r[:,7],'oppftr':r[:,9],'ostl':ot[:,5],'pos':F['pos'][i]*1.,
      'now':F['now'][i],'nowp':F['nowp'][i],'newo':F['newo'][i],'back':F['back'][i],'startnow':F['start'][i]*1.}
    y=(a[:,4]>line)*1.
    meta=dict(season=a[:,0],game=a[:,1],ath=a[:,2],act=a[:,4],line=line,oo=a[:,O],ou=a[:,U],y=y,sd=s,mu=mu,day=F['day'][i],ol=a[:,5],cl=a[:,8],co=a[:,9],cu=a[:,10],pre=a[:,11],e30=e30)
    return feat,meta
for lab,arg in (('open',(5,6,7,0)),('close',(8,9,10,2))):
    f,me=build(*arg); np.savez(HERE+f'/t_{lab}.npz',names=np.array(list(f)),M=np.column_stack([f[k] for k in f]).astype(np.float32),**{'m_'+k:v for k,v in me.items()})
    print(lab,len(me['y']),'features',len(f)); 
    s=me['season']; 
    for q in ('z10','zprojopp','zcross','h10'): print('   ',q,'correlation with (result - price):',[round(float(np.corrcoef(np.nan_to_num(f[q][s==y]),(me['y']-f['p'])[s==y])[0,1]),4) for y in (2024,2025,2026)])
