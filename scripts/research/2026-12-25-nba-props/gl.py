"""DraftKings opening and closing spread and total for this season's games (one small request per game)."""
import json,gzip,urllib.request,time,os
from concurrent.futures import ThreadPoolExecutor
from common import *
fn=HERE+'/gl2027.json'
def am_(x): 
    try: return float(str((x or {}).get('american')).replace('+',''))
    except Exception: return None
def one(i):
    u=f'https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{i}/competitions/{i}/odds/100'
    for k in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=30) as f: d=json.loads(f.read())
            h=d.get('homeTeamOdds') or {}; r={}
            for w in('open','close'):
                r[w]=(am_((h.get(w) or {}).get('pointSpread')),am_((d.get(w) or {}).get('total')))
            r['spread'],r['total']=d.get('spread'),d.get('overUnder'); return str(i),r
        except Exception as e: err=str(e); time.sleep(1.5*(k+1))
    return str(i),{'err':err[:60]}
ids=[g['id'] for g in games({2027})]
with ThreadPoolExecutor(6) as ex: out=dict(ex.map(one,ids))
json.dump(out,open(fn,'w')); print(len(out),sum('err' in v for v in out.values()),list(out.items())[:3])
