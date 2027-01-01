"""One row per player x market x game: opening and closing line with both prices, plus the actual result."""
from common import *
import time
t0=time.time()
def ok_pair(o1,o2,lo=1.02,hi=1.14):
    if not o1 or not o2: return False
    s=1/o1+1/o2
    return lo<=s<=hi and max(o1,o2)<=3.0 and min(o1,o2)>=1.4
out=[]; cnt=collections.Counter()
for y in (2024,2025,2026,2027):
    bx=box(y)
    for g in games({y}):
        dk=g['provider']==100; grp=collections.OrderedDict()
        for r in g['rows']:
            if r[0] in T and r[2]: grp.setdefault((r[0],r[2]),[]).append(r)
        for (t,a),rs in grp.items():
            if dk:
                if len(rs)!=2: cnt['dk odd']+=1; continue
                ps=[(rs[0],rs[1])]
            else:
                o=collections.OrderedDict()
                for r in rs:
                    s=r[8] or r[9]
                    if s in('over','under') and r[4]: o.setdefault((r[4],(r[7] or '')[:13]),{})[s]=r
                ps=[(v['over'],v['under']) for v in o.values() if len(v)==2]
                ps=[p for p in ps if ok_pair(dec(am(p[0][3])),dec(am(p[1][3])))]
                if not ps: cnt['no main pair']+=1; continue
            o,u=max(ps,key=lambda p:p[0][7] or '')
            b=bx.get((g['id'],a))
            if not b: cnt['no box']+=1; continue
            if not b['minutes']: cnt['did not play']+=1; continue
            v=sum(b[k] or 0 for k in T[t])
            co,cu=dec(am(o[3])),dec(am(u[3])); oo,ou=dec(am(o[5])),dec(am(u[5]))
            cl=float(o[4]) if o[4] else None; ol=float(o[6]) if o[6] and o[6]==u[6] else None
            if not ok_pair(co,cu) or o[4]!=u[4]: cl=co=cu=None
            if not ok_pair(oo,ou): ol=oo=ou=None
            if cl is None and ol is None: cnt['no usable line']+=1; continue
            if any(x is not None and x%1==0 for x in (cl,ol)): cnt['whole-number line']+=1
            out.append((y,g['id'],g['start'],a,int(t),v,ol,oo,ou,cl,co,cu,1 if (o[7] or '')<=g['start'] else 0)); cnt[y]+=1
A=np.array([[np.nan if x is None else x for x in (r[0],int(r[1]),int(r[3]),r[4],r[5],r[6],r[7],r[8],r[9],r[10],r[11],r[12])] for r in out],float)
np.save('lines.npy',A); json.dump([r[2] for r in out],open('starts.json','w'))
print(dict(cnt),'%.0fs'%(time.time()-t0)); 
for y in (2024,2025,2026,2027):
    m=A[:,0]==y; print(y,'games',len(set(A[m,1])),'lines',m.sum(),'with open',np.isfinite(A[m,5]).sum(),'with close',np.isfinite(A[m,8]).sum())
