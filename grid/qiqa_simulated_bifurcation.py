"""CPU ballistic simulated bifurcation, with auxiliary spin for Ising fields.
Goto et al., Sci. Adv. 7, eabe7953 (2021). Fixed budget; no exact repair.
"""
import numpy as np
from grid.accelerated_qubo import ising
from grid.qiqa_controlled_qaoa import penalized


def coupling(l,q,k,scale=1.):
    ll,qq=penalized(l,q,k,scale)
    h,j=ising(ll,qq)
    n=len(h)
    # E(z)=h.z+z^T j z = -1/2 s^T J s, z_i=s_i*s_aux.
    J=np.zeros((n+1,n+1))
    J[:n,:n]=-(j+j.T)
    J[:n,n]=J[n,:n]=-h
    return J


def sample_sb(l,q,k,seed,agents=2048,steps=100,dt=.2,scale=1.):
    if agents<1 or steps<1 or not 0<dt<=.5: raise ValueError("Invalid SB budget")
    J=coupling(l,q,k,scale)
    n=len(J)
    rng=np.random.default_rng(seed)
    x=rng.uniform(-.1,.1,(agents,n))
    y=rng.uniform(-.1,.1,(agents,n))
    c0=.5/max(np.linalg.norm(J,2),1e-12)
    for step in range(steps):
        pump=(step+1)/steps
        y+=dt*(-(1-pump)*x+c0*(x@J))
        x+=dt*y
        wall=np.abs(x)>1
        x=np.clip(x,-1,1)
        y[wall]=0
    s=np.where(x>=0,1,-1)
    bits=(1-s[:,:-1]*s[:,-1:])//2
    states,counts=np.unique(bits,axis=0,return_counts=True)
    return {"".join(map(str,b)):int(c) for b,c in zip(states,counts)}
