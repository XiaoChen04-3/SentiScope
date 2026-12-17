"""Independent checks on exported snapshots, no service access."""
import hashlib, json, sys
from pathlib import Path
from collections import Counter
from sentiscope.messages import read
from sentiscope.storage import db_file, load_research_table

def verify(base):
    manifest=json.loads((base/'manifest.json').read_text('utf8'))
    for name,checksum in manifest['files'].items():
        assert hashlib.sha256((base/name).read_bytes()).hexdigest()==checksum,name
    data=list(read(base/'labels.jsonl'))
    traces={r['version'] for r in read(base/'trace.jsonl')}
    assert len(data)==len({(r['target'],r['mid']) for r in data})==manifest['targets']
    assert all(r['version'] in traces and r.get('quote','') in r['text'] for r in data)
    assert all(r['observed'] for r in data) or manifest['clock']=='published'
    db_path = db_file(base)
    def rows(name):
        return load_research_table(db_path, name.removesuffix('.csv'))
    def empty(val):
        return val in (None, '')
    if manifest.get('focus'):
        assert len(data)==manifest['messages']==len({r['mid'] for r in data})
        assert all(r['target']==manifest['focus'] and not r['model_clipped'] for r in data)
        pending={r['version'] for r in read(base/'pending.jsonl')}
        assert pending=={r['version'] for r in data if r['state']=='待标注'}
        daily={r['day']:r for r in rows('by_day') if r['horizon']=='stance'}
        market=list(rows('daily_market'))
        assert len(market)==len(daily)==len({r['day'] for r in market})
        for r in market:
            assert all(r[k]==daily[r['day']][k] for k in ['target','total','n','known','S'])
            if r['status']=='有日线':
                assert abs(100*(float(r['close'])/float(r['pre_close'])-1)-float(r['pct_chg']))<.01
            else:assert empty(r['close']) and empty(r['pct_chg'])
    for name in ['overview','clusters','by_day','timeline','topic_timeline']:
        total=0
        for x in rows(name):
            n,b,s,z,u=(int(x[f]) for f in ['n','bull','bear','neutral','unknown'])
            assert n==b+s+z+u
            assert n+sum(int(x[k]) for k in ['copies','empty','off_target','uncertain','pending'])==int(x['total'])
            if n==u:assert empty(x['S'])
            else:assert abs(float(x['S'])-(b-s)/(n-u))<=.00000051
            if int(x['eligible'])<5:assert empty(x['bull_coverage']) and empty(x['bear_coverage'])
            if x.get('horizon')=='stance':total+=n
            if 'minutes' in x:assert x['end']<=manifest['cutoff']
        if name in ('overview','clusters','by_day'):
            assert total==manifest['states']['有效']
    print(base,len(data),Counter(r['state'] for r in data),'OK')

if __name__=='__main__':
    for folder in sys.argv[1:]:verify(Path(folder))
