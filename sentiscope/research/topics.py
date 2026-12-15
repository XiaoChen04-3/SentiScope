"""Frozen local encoder + causal single-pass topic assignment."""
import hashlib
from pathlib import Path
from collections import defaultdict
import numpy as np
import requests

BASE='https://huggingface.co/Xenova/bge-small-zh-v1.5/resolve/75c43b069aac4d136ba6bc1122f995fedcfd2781/'
FILES={'tokenizer.json':'48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26',
       'onnx/model_quantized.onnx':'15b717c382bcb518ba457b93ea6850ede7f4f1cd8937454aa06972366cd19bcc'}

def artifacts(root):
    root.mkdir(exist_ok=True,parents=True)
    for name,expected in FILES.items():
        path=root/Path(name).name
        if not path.exists():
            resp=requests.get(BASE+name,timeout=100)
            resp.raise_for_status()
            if hashlib.sha256(resp.content).hexdigest()!=expected: raise ValueError('model mismatch')
            path.write_bytes(resp.content)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=expected: raise ValueError('model mismatch')

def unit(v):
    return v/max(float(np.linalg.norm(v)),1e-12)

def encode(tasks,root=Path('.work/bge')):
    import onnxruntime as ort
    from tokenizers import Tokenizer
    from sentiscope.messages import digest
    artifacts(root)
    cache=root/'vectors'
    cache.mkdir(exist_ok=True)
    tok=Tokenizer.from_file(str(root/'tokenizer.json'))
    tok.no_truncation()
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=3
    model=ort.InferenceSession(str(root/'model_quantized.onnx'),opt,providers=['CPUExecutionProvider'])
    result={}
    for r in tasks:
        text=r['text']
        if text in result:continue
        parts=tok.encode(text,add_special_tokens=False).ids
        path=cache/(digest(text if len(parts)<=254 else 'all-chunks-v1:'+text)+'.npy')
        if not path.exists():
            vecs=[]
            for pos in range(0,max(1,len(parts)),254):
                chunk=parts[pos:pos+254]
                ids=np.asarray([[tok.token_to_id('[CLS]'),*chunk,tok.token_to_id('[SEP]')]],dtype=np.int64)
                v=model.run(None,dict(input_ids=ids,attention_mask=np.ones_like(ids),
                                      token_type_ids=np.zeros_like(ids)))[0][0,0]
                vecs.append(unit(v)*max(1,len(chunk)))
            np.save(path,unit(np.sum(vecs,axis=0)),allow_pickle=False)
        result[text]=np.load(path,allow_pickle=False)
    return result

def vector(r,vectors):
    topic=r.get('topic') or r['text']
    return np.concatenate((vectors[topic]*np.sqrt(.72),vectors[r['text']]*np.sqrt(.28)))

def assign(rows,vectors,threshold):
    groups=defaultdict(list)
    for r in sorted(rows,key=lambda x:(x['at'],x['mid'])):
        if not r['text']:continue
        clusters=groups[r['target']]
        v=vector(r,vectors)
        score,k=max(((float(v @ unit(c)),i) for i,c in enumerate(clusters)),default=(-1,-1))
        if score<threshold:
            k=len(clusters)
            clusters.append(v.copy())
        else:
            clusters[k]+=v
        r['cluster']=f'T{k+1:03}'
        r['match']=round(score,5) if score>=threshold else None

if __name__=='__main__':
    from sentiscope.messages import read
    from collections import Counter
    rows=[dict(r,target='BK0088') for r in read(Path('research_run/messages.jsonl'))]
    vectors=encode(rows)
    for t in (.57,.61,.65,.69,.73,.77):
        assign(rows,vectors,t)
        c=Counter(r['cluster'] for r in rows)
        print(t,len(c),c.most_common(5),sum(i==1 for i in c.values()))
