import json,gzip,glob,collections,os,datetime as dt
import numpy as np, pyarrow.parquet as pq
HERE=os.path.dirname(os.path.abspath(__file__))
B='/home/user/sportsdataverse/hoopr-nba-data/nba/player_box/parquet/player_box_%d.parquet'
T={'1':('points',),'2':('assists',),'3':('rebounds',),'4':('three_point_field_goals_made',),'5':('steals',),'6':('blocks',),
   '87':('points','assists'),'88':('points','rebounds'),'89':('assists','rebounds'),'90':('points','rebounds','assists')}
NAME={'1':'points','2':'assists','3':'rebounds','4':'threes','5':'steals','6':'blocks','87':'pts+ast','88':'pts+reb','89':'reb+ast','90':'pts+reb+ast'}
def am(s):
    if s in (None,''): return None
    s=str(s).strip()
    if s.lower() in ('even','ev'): return 100.0
    try: return float(s)
    except ValueError: return None
def dec(a): return None if a is None or a==0 else (1+a/100 if a>0 else 1-100/a)
def box(y):
    out={}
    for r in pq.read_table(B%y).to_pylist(): out[(str(r['game_id']),str(r['athlete_id']))]=r
    return out
def games(years):
    for fn in sorted(glob.glob(HERE+'/raw/*.json.gz')):
        g=json.load(gzip.open(fn,'rt'))
        if g['season'] in years: g['id']=str(g['id']); yield g
