"""Strategy-independent market compiler: raw bars -> primitive Universe Image v0."""
import numpy as np
from .contracts import UniverseSpec

class UniverseImage:
    def __init__(self, spec, cols, events):
        self.spec,self.cols,self.events=spec,cols,events

class MarketCompiler:
    def __init__(self,spec): self.spec=spec
    def compile(self,bars):
        n=len(bars); ts=np.fromiter((b.close_at for b in bars),np.int64,n)
        op=np.fromiter((b.open_at for b in bars),np.int64,n)
        o=np.fromiter((b.o for b in bars),np.float64,n); h=np.fromiter((b.h for b in bars),np.float64,n)
        l=np.fromiter((b.l for b in bars),np.float64,n); c=np.fromiter((b.c for b in bars),np.float64,n)
        v=np.fromiter((b.volume for b in bars),np.float64,n)
        gaps=np.flatnonzero(op[1:]!=ts[:-1]).astype(np.int64)+1
        tf={step:np.flatnonzero(ts%step==0).astype(np.int64) for step in self.spec.timeframes}
        cols={'ts':ts,'open_at':op,'o':o,'h':h,'l':l,'c':c,'v':v}
        events={'gap_idx':gaps,'tf_close_idx':tf}
        return UniverseImage(self.spec,cols,events)
