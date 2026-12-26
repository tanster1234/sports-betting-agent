import json,math,sys
S=sys.argv[1]; R=json.load(open(S+'/kall_in.json')); G={}
for d in json.load(open(S+'/kall.json')).values(): G.update({int(i):v for i,v in d.items()})
x=[]
for i,(t,b,a,ts,oi) in G.items():
    r=R[i]
    if b!=b or a!=a or a<=b or b<=0 or a>=1: continue
    mid=(a+b)/2; pk=mid if r['side']=='over' else 1-mid; cons=b if r['side']=='over' else 1-a; x.append(dict(r,bid=b,ask=a,v=pk*r['price']-1,c=cons*r['price']-1,k=pk,d=None if r['pdk'] is None else (r['pdk'] if r['side']=='over' else 1-r['pdk'])))
def cl(v,g):
    n=len(v); m=sum(v)/n; by={}
    for a,b in zip(v,g): by[b]=by.get(b,0)+a-m
    return m,math.sqrt(sum(s*s for s in by.values()))/n
def show(lab,q):
    if len(q)<5: return
    m,se=cl([r['v'] for r in q],[r['game'] for r in q]); c,_=cl([r['c'] for r in q],[r['game'] for r in q]); z=[r for r in q if r['d'] is not None]; d=sum(r['d']*r['price']-1 for r in z)/len(z); w=sum(r['won'] for r in q); ret=sum(r['price']-1 if r['won'] else -1 for r in q)/len(q)
    print(f"{lab}: n={len(q)}; worth at Kalshi's middle price {100*m:+.1f}% (+-{196*se:.1f}, t {m/se:.1f}); at the cautious end of its quote {100*c:+.1f}%; at DraftKings' corrected close {100*d:+.1f}%; won {w}-{len(q)-w}, return {100*ret:+.1f}%; our side's chance: Kalshi {100*sum(r['k'] for r in q)/len(q):.1f}%, DraftKings {100*sum(r['d'] for r in z)/len(z):.1f}%")
print(len(R),'picks since Nov 20;',len(G),'found with a candle;',len(x),'two-sided'); show('all',x); show('quote up to 4 cents wide',[r for r in x if r['ask']-r['bid']<=.0401]); show('up to 2 cents wide',[r for r in x if r['ask']-r['bid']<=.0201])
