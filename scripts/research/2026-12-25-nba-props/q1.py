from stats import *
A=load(); 
def ret(act,line,o,side): 
    d=(act-line)*(1 if side=='over' else -1); return np.where(d>0,o-1,np.where(d==0,0,-1))
for lab,seas in (('ESPN BET, Dec 2023 - Nov 2025',(2024,2025,2026)),('DraftKings, this season',(2027,))):
    m0=np.isin(A[:,0],seas); print('==',lab)
    for when,(L,O,U) in (('open',(5,6,7)),('close',(8,9,10))):
        x=A[m0&np.isfinite(A[:,L])]; 
        ov=ret(x[:,4],x[:,L],x[:,O],'over'); un=ret(x[:,4],x[:,L],x[:,U],'under')
        print(f' {when:5s} margin {100*np.mean(1/x[:,O]+1/x[:,U]-1):.1f}%  every over {fmt(roi(ov,x[:,1]))}   every under {fmt(roi(un,x[:,1]))}')
        for t in NAME:
            k=x[:,3]==t
            if k.sum()<300: continue
            print(f'     {NAME[t]:12s} over {fmt(roi(ov[k],x[k,1]))}   under {fmt(roi(un[k],x[k,1]))}')
    x=A[m0&np.isfinite(A[:,8])]; p=devig(x[:,9],x[:,10]); y=(x[:,4]>x[:,8]); print(' closing price: no-vig chance of the over against how often it won')
    for lo,hi in ((.25,.35),(.35,.4),(.4,.45),(.45,.5),(.5,.55),(.55,.6),(.6,.65),(.65,.75)):
        k=(p>=lo)&(p<hi)
        if k.sum()>200:
            r=roi(y[k]-p[k],x[k,1]); print(f'     said {100*p[k].mean():.1f}%  won {100*y[k].mean():.1f}%  n={k.sum()}  gap {100*r[0]:+.1f} pts (t {r[0]/r[1]:+.1f})')
