"""Adaptive execution planner. Chooses execution shape, never strategy outcome."""
from dataclasses import dataclass
@dataclass(frozen=True)
class Plan:
    mode:str
    candidate_density:float
    share_prefix:bool=False

class AdaptivePlanner:
    def choose(self,candidates,total,shared=False):
        d=0.0 if total==0 else candidates/total
        if d<.02: mode='sparse'
        elif d<.60: mode='vector'
        else: mode='dense_fused'
        return Plan(mode,d,shared)
