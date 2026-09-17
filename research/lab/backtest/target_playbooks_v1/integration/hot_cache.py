"""Validated local research cache. Never replaces strict source audit."""
import hashlib, pickle
from dataclasses import asdict
from pathlib import Path

VERSION = 1

def db_fingerprint(path):
    p=Path(path).resolve(strict=True); st=p.stat()
    # Cheap invalidation identity; cache payload also carries audited selection hashes.
    return (str(p),st.st_size,st.st_mtime_ns)

def cache_key(path,selection):
    raw=repr((VERSION,db_fingerprint(path),asdict(selection))).encode()
    return hashlib.sha256(raw).hexdigest()[:24]

def load(cache_dir,path,selection):
    f=Path(cache_dir)/(cache_key(path,selection)+'.pkl')
    if not f.exists(): return None
    with f.open('rb') as h: payload=pickle.load(h)
    if payload.get('version')!=VERSION or payload.get('db')!=db_fingerprint(path): return None
    return payload['streams'],payload['audit']

def save(cache_dir,path,selection,streams,audit):
    d=Path(cache_dir); d.mkdir(parents=True,exist_ok=True)
    f=d/(cache_key(path,selection)+'.pkl'); tmp=f.with_suffix('.tmp')
    payload={'version':VERSION,'db':db_fingerprint(path),'streams':streams,'audit':audit}
    with tmp.open('wb') as h: pickle.dump(payload,h,pickle.HIGHEST_PROTOCOL)
    tmp.replace(f); return f
