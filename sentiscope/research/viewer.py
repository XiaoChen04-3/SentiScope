"""Create a self-contained research viewer from audited tables."""
import csv,json,sys,hashlib
from pathlib import Path
from sentiscope.messages import read

def render(base):
    def table(name):
        with (base/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f))
    data=dict(market=table('daily_market') if (base/'daily_market.csv').exists() else [],
              focus='focus' in json.loads((base/'manifest.json').read_text('utf8')),
              summary=table('overview'),daily=table('by_day'),clusters=table('examples'),
              labels=[{k:r.get(k) for k in 'mid target name at stance screened short long unspecified cluster emotion intent topic quote text review_flags state truncated model_clipped'.split()}
                      for r in read(base/'labels.jsonl')],
              urls={r['mid']:r['url'] for r in read(base/'trace.jsonl') if r['url']},
              meta=json.loads((base/'manifest.json').read_text('utf8')))
    meta=data['meta']
    data['meta']={k:meta[k] for k in ['clock','model','cutoff']}
    template=Path(__file__).with_name('template.html').read_text('utf8')
    shared=Path(__file__).parents[1]/'reporting'
    template=template.replace('__TEXT_HELPERS__',(shared/'text.js').read_text('utf8'))
    template=template.replace('__TEXT_STYLE__',(shared/'text.css').read_text('utf8'))
    (base/'index.html').write_text(template.replace('__PAYLOAD__',json.dumps(data,ensure_ascii=False).replace('<',r'\u003c')),encoding='utf8')
    meta['files']['index.html']=hashlib.sha256((base/'index.html').read_bytes()).hexdigest()
    (base/'manifest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')

if __name__=='__main__':
    render(Path(sys.argv[1]))
