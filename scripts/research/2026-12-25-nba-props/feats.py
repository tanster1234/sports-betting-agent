"""Pre-game information for every player-game, from earlier games only. Saves arrays used by the model."""
from common import *
import time,datetime as dt
t0=time.time()
K=['minutes','points','assists','rebounds','three_point_field_goals_made','steals','blocks','three_point_field_goals_attempted',
   'field_goals_attempted','free_throws_attempted','turnovers','offensive_rebounds']
cols=['game_id','athlete_id','team_id','opponent_team_id','game_date_time','season','starter','home_away','athlete_position_abbreviation']+K
R=[]
for y in (2023,2024,2025,2026,2027):
    d=pq.read_table(B%y,columns=cols).to_pylist(); R+=[r for r in d if r['minutes'] and r['minutes']>0]
R.sort(key=lambda r:(r['game_date_time'],r['game_id'],r['team_id'])); N=len(R)
X=np.array([[float(r[k] or 0) for k in K] for r in R]); print('player-games',N,'%.0fs'%(time.time()-t0))
day=np.array([r['game_date_time'].timestamp()/86400 for r in R]); gid=np.array([r['game_id'] for r in R]); ath=np.array([r['athlete_id'] for r in R])
team=np.array([r['team_id'] for r in R]); opp=np.array([r['opponent_team_id'] for r in R]); sea=np.array([r['season'] for r in R])
start=np.array([bool(r['starter']) for r in R]); home=np.array([r['home_away']=='home' for r in R])
pos=np.array([{'G':0,'F':1,'C':2}.get((r['athlete_position_abbreviation'] or 'F')[-1:],1) for r in R])
HL=(3,10,30); E=np.full((N,3,len(K)),np.nan); prev=np.full((N,20),-1,int); since=np.full(N,np.nan); ng=np.zeros(N,int); ns=np.zeros(N,int); st=np.full(N,np.nan)
by=collections.defaultdict(list)
for i in range(N): by[ath[i]].append(i)
for a,ix in by.items():
    x=X[ix]; n=len(ix)
    for h,hl in enumerate(HL):
        w=0.5**(1/hl); s=np.zeros(len(K)); W=0.
        for j in range(n):
            if j: E[ix[j],h]=s/W
            s=s*w+x[j]; W=W*w+1
    s=W=0.; w=0.5**(1/8); c=0; ls=None
    for j,i in enumerate(ix):
        if ls!=sea[i]: c=0; ls=sea[i]
        ng[i]=j; ns[i]=c; c+=1
        if j: st[i]=s/W; since[i]=day[i]-day[ix[j-1]]
        s=s*w+start[i]; W=W*w+1
        p=ix[max(0,j-20):j][::-1]; prev[i,:len(p)]=p
print('player history','%.0fs'%(time.time()-t0))
# team level: what each team allows, by position group, per possession, against the league
g2=collections.OrderedDict()
for i in range(N): g2.setdefault((gid[i],team[i]),[]).append(i)
tg={}; 
for (g,t),ix in g2.items():
    x=X[ix]; tot=x.sum(0); poss=tot[8]+0.44*tot[9]-tot[11]+tot[10]
    grp=np.zeros((3,len(K))); np.add.at(grp,pos[ix],x); tg[(g,t)]=(tot,poss,grp)
S=['s_alw','s_w']; al={}; lg=None; lgW=0.; w=0.5**(1/12); wl=0.5**(1/300)
opp_ratio=np.full((N,len(K)),np.nan); pace=np.full(N,np.nan); opp_tot=np.full((N,len(K)),np.nan); tpts=np.full(N,np.nan); tday={}; rest=np.full(N,np.nan); orest=np.full(N,np.nan)
own={}
for (g,t),ix in g2.items():
    o=opp[ix[0]]
    d=al.get(o)      # what the opponent has allowed so far
    if d is not None and lg is not None and lgW>40:
        lr=lg[0]/lg[1]; k=6.0
        r=(d[0]/d[1]*d[2]+lr*k)/(d[2]+k)/np.maximum(lr,1e-9)          # shrunk ratio, 3 x K
        for i in ix: opp_ratio[i]=r[pos[i]]
        lt=lg[0].sum(0)/lg[1]; opp_tot[ix]=((d[0].sum(0)/d[1]*d[2]+lt*k)/(d[2]+k))/np.maximum(lt,1e-9)
        a=own.get(t); b=own.get(o)
        if a and b: pace[ix]=(a[0]/a[1]+b[0]/b[1])/2/(lg[1]/lgW); tpts[ix]=a[2]/a[1]
    if t in tday: rest[ix]=day[ix[0]]-tday[t]
    if o in tday: orest[ix]=day[ix[0]]-tday[o]
    # update after both teams of the game were read: do it when the second team comes round
    if (g,o) in tg and list(tg[(g,o)])and (g,'done',o) in al:
        for (me,ot) in ((t,o),(o,t)):
            tot,poss,grp=tg[(g,ot)]; dd=al.get(me)
            if dd is None: al[me]=[grp.copy(),poss,1.]
            else: dd[0]=dd[0]*w+grp; dd[1]=dd[1]*w+poss; dd[2]=dd[2]*w+1
            if lg is None: lg=[grp.copy(),poss]; lgW=1.
            else: lg=[lg[0]*wl+grp,lg[1]*wl+poss]; lgW=lgW*wl+1
            oo=own.get(ot); tt,pp,_=tg[(g,ot)]
            own[ot]=[pp,1.,tt[1]] if oo is None else [oo[0]*w+pp,oo[1]*w+1,oo[2]*w+tt[1]]
            tday[me]=day[ix[0]]
    else: al[(g,'done',t)]=True
print('team level','%.0fs'%(time.time()-t0))
# regular teammates missing: in the team's previous game (known in the morning) and tonight (known just before the start)
cur={}; reg=collections.defaultdict(dict); num=collections.Counter(); lastp={}
lag=np.zeros(N); lagp=np.zeros(N); now=np.zeros(N); nowp=np.zeros(N); newo=np.zeros(N); back=np.zeros(N)
for (g,t),ix in g2.items():
    num[t]+=1; n=num[t]; pl={ath[i] for i in ix}; rr=reg[t]
    R_={a:v for a,v in rr.items() if v[0]>=22 and n-v[1]<=16 and cur.get(a)==t}
    lp=lastp.get(t,set()); outprev={a for a in R_ if a not in lp}; outnow={a for a in R_ if a not in pl}
    for i in ix:
        a0=ath[i]; f=lambda S_,same=False: sum(R_[a][0] for a in S_ if a!=a0 and (not same or R_[a][2]==pos[i]))
        lag[i]=f(outprev); lagp[i]=f(outprev,True); now[i]=f(outnow); nowp[i]=f(outnow,True); newo[i]=f(outnow-outprev); back[i]=f(outprev-outnow)
    for i in ix:
        a=ath[i]; m=X[i,0]; v=rr.get(a); rr[a]=[m,n,pos[i]] if v is None else [v[0]*.88+m*.12,n,pos[i]]; cur[a]=t
    lastp[t]=pl
print('absences','%.0fs'%(time.time()-t0))
np.savez(HERE+'/feats.npz',X=X,E=E,prev=prev,since=since,ng=ng,ns=ns,st=st,gid=gid,ath=ath,team=team,opp=opp,sea=sea,home=home,pos=pos,start=start,day=day,
  opp_ratio=opp_ratio,opp_tot=opp_tot,pace=pace,tpts=tpts,rest=rest,orest=orest,lag=lag,lagp=lagp,now=now,nowp=nowp,newo=newo,back=back)
print('done','%.0fs'%(time.time()-t0)); 
i=np.where(ng>60)[0][-5:]; print(E[i][:,1,:4].round(1),opp_ratio[i][:,1].round(2),pace[i].round(3),rest[i].round(1),lag[i].round(0),now[i].round(0))
