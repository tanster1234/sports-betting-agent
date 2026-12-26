"""When are the opening lines posted, and how much of the day's move has happened by 8:20 AM ET? (Dec 16 snapshot)"""
from mdl import *
import json,gzip,collections,datetime as dt
from common import box,games,T,am,dec
S=HERE+'/..'; rows=json.load(open(S+'/d1216/props_dk_fd.json')); bx=box(2027); nz=lambda s:s.lower().replace('.','').replace("'",'')
nm={nz(r['athlete_display_name']):a for (g,a),r in bx.items()}; MK={'player_points':1,'player_assists':2,'player_rebounds':3,'player_threes':4}
snap={}
for r in rows:
    a=nm.get(nz(r['description']))
    if a: snap.setdefault((r['book'],MK[r['market']],int(a),r['point']),{})[r['name']]=dec(r['price'])
names,M,me=tab('open'); P=np.load('pred_open.npy'); mk=M[:,names.index('mkt')].astype(int); d16=np.array([i for i in range(len(me['y'])) if me['season'][i]==2027 and dt.datetime.fromtimestamp(me['day'][i]*86400,dt.timezone.utc).strftime('%Y-%m-%dT%H')>='2026-12-16T20' and dt.datetime.fromtimestamp(me['day'][i]*86400,dt.timezone.utc).strftime('%Y-%m-%dT%H')<'2026-12-17T08'])
x=[];cost=[]
for i in d16:
    for (b,t,a,pt),v in snap.items():
        if b=='draftkings' and t==mk[i] and a==int(me['ath'][i]) and len(v)==2 and np.isfinite(me['cl'][i]):
            s=me['sd'][i]; mu=lambda l,o,u:l+norm.ppf(float(devig(np.array([o]),np.array([u]))[0]))*s
            a0=mu(me['line'][i],me['oo'][i],me['ou'][i]); a1=mu(pt,v['Over'],v['Under']); a2=mu(me['cl'][i],me['co'][i],me['cu'][i]); x.append(((a1-a0)/s,(a2-a0)/s,i,pt,v['Over'],v['Under']))
Y=np.array([(p[0],p[1]) for p in x]); print('Dec 16: lines matched',len(Y),'share of the open-to-close move done by 8:20 AM: %.0f%%'%(100*(Y[:,0]*Y[:,1]).sum()/(Y[:,1]**2).sum()),' size of move open->morning %.3f sd, open->close %.3f sd'%(abs(Y[:,0]).mean(),abs(Y[:,1]).mean()))
# value of model picks at the open and at the morning price that day
ph=P[:,0]; 
for bar in (0,.02,.04):
    o=[];mo=[];res=[]
    for dm,dc,i,pt,ov,un in x:
        eo,eu=ph[i]*me['oo'][i]-1,(1-ph[i])*me['ou'][i]-1
        if max(eo,eu)<bar: continue
        side=eo>=eu; z=norm.ppf(ph[i])*me['sd'][i]+me['line'][i]; pm=norm.cdf((z-pt)/me['sd'][i]); o.append(max(eo,eu)); mo.append((pm*ov if side else (1-pm)*un)-1); res.append((me['act'][i]>pt)==side)
    if o: print(f'  picks at {100*bar:.0f}%+: {len(o)}; claimed value at the open {100*np.mean(o):.1f}%, at the 8:20 AM price {100*np.mean(mo):.1f}%; still at the bar in the morning {np.mean(np.array(mo)>=bar)*100:.0f}%')
# posting time of lines that never changed
h=collections.Counter(); n=0
for g in games({2027}):
    s=dt.datetime.strptime(g['start'],'%Y-%m-%dT%H:%MZ')
    for r in g['rows']:
        if r[0] in T and r[2] and r[3]==r[5] and r[4]==r[6] and r[7] and r[7]<=g['start']:
            u=dt.datetime.strptime(r[7],'%Y-%m-%dT%H:%MZ'); n+=1
            loc=u-dt.timedelta(hours=5); sl=s-dt.timedelta(hours=5); dd=(sl.date()-loc.date()).days; h['day before, '+('evening' if loc.hour>=17 else 'earlier') if dd>=1 else 'game day '+('before 8 AM' if loc.hour<8 else '8 AM-noon' if loc.hour<12 else 'after noon')]+=1
print('last-update times of lines that never changed (n=%d):'%n,{k:f'{100*v/n:.0f}%' for k,v in h.most_common()})
