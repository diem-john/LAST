"""Batched full-statevector Monte Carlo trajectories; no MPS truncation.

Bit q=0 is the least significant internal index and first output character.
Channels match CUDA-Q Depolarization2(p) and AmplitudeDampingChannel(p).
One independent trajectory per noisy shot; no terminal bit-flip approximation.
"""
from collections import Counter
import math
import numpy as np


class Trajectories:
    def __init__(self, n, gates, device="cuda", precision="float32"):
        import torch
        self.t=torch
        self.device=torch.device(device)
        if self.device.type=="cuda" and not torch.cuda.is_available():
            raise RuntimeError("PyTorch CUDA is unavailable; use torch-cpu for checks or install a compatible CUDA build")
        self.n=n
        self.gates=list(gates)
        self.real=torch.float64 if precision=="float64" else torch.float32
        self.dtype=torch.complex128 if precision=="float64" else torch.complex64
        self.idx=torch.arange(1<<n,device=self.device,dtype=torch.long)
        self.perms={}
        self.phases={}
        for name,a,b,angle in self.gates:
            if name=="cx" and (a,b) not in self.perms:
                self.perms[a,b]=self.idx ^ (((self.idx>>a)&1)<<b)
            if name=="rz" and (a,angle) not in self.phases:
                signs=1-2*((self.idx>>a)&1)
                self.phases[a,angle]=torch.exp((-0.5j*angle)*signs.to(self.real))

    def _pair(self,s,a):
        return s.reshape(s.shape[0],-1,2,1<<a)

    def _one(self,s,name,a,angle):
        v=self._pair(s,a)
        lo=v[:,:,0,:].clone();hi=v[:,:,1,:].clone()
        if name=="x":
            v[:,:,0,:]=hi;v[:,:,1,:]=lo
        elif name=="h":
            v[:,:,0,:]=(lo+hi)/math.sqrt(2);v[:,:,1,:]=(lo-hi)/math.sqrt(2)
        elif name=="rx":
            c=math.cos(angle/2);d=-1j*math.sin(angle/2)
            v[:,:,0,:]=c*lo+d*hi;v[:,:,1,:]=d*lo+c*hi
        elif name=="y":
            v[:,:,0,:]=-1j*hi;v[:,:,1,:]=1j*lo
        elif name=="z":
            v[:,:,1,:]=-hi
        else: raise ValueError(name)

    def _damp(self,s,a,p,gen):
        t=self.t
        v=self._pair(s,a)
        lo=v[:,:,0,:].clone();hi=v[:,:,1,:].clone()
        # Jump probability = p * excited-state population per trajectory.
        jump_p=(p*hi.abs().square().sum(dim=(1,2))).clamp(0,1)
        jump=t.rand(s.shape[0],device=self.device,dtype=self.real,generator=gen)<jump_p
        # Apply normalized conditional Kraus branch. Avoid divisions by zero
        # in the branch that was not selected.
        tiny=t.finfo(self.real).tiny
        norm=t.where(jump,jump_p,1-jump_p).clamp_min(tiny).sqrt()[:,None,None]
        v[:,:,0,:]=t.where(jump[:,None,None],math.sqrt(p)*hi,lo)/norm
        v[:,:,1,:]=t.where(jump[:,None,None],0.,math.sqrt(1-p)*hi)/norm

    def _depol(self,s,a,b,p,rng):
        # Independent Pauli draws, probability p/15 for each nonidentity pair.
        # Use sparse error rows instead of operating on every trajectory twice.
        error=np.flatnonzero(rng.random(s.shape[0])<p)
        if not len(error):return
        code=rng.integers(1,16,size=len(error))
        for c in np.unique(code):
            rows=self.t.as_tensor(error[code==c],device=self.device,dtype=self.t.long)
            sub=s.index_select(0,rows)
            for qubit,pauli in ((a,int(c)//4),(b,int(c)%4)):
                if pauli:self._one(sub,("i","x","y","z")[pauli],qubit,0.)
            s.index_copy_(0,rows,sub)

    def states(self,shots,model,p,rng,gen):
        t=self.t
        if model not in ("depolarization2","amplitude_damping") or not 0<=p<=1:
            raise ValueError("Unsupported channel or probability")
        s=t.zeros((shots,1<<self.n),device=self.device,dtype=self.dtype)
        s[:,0]=1
        for name,a,b,angle in self.gates:
            if name=="cx":
                s=s.index_select(1,self.perms[a,b])
                if p and model=="depolarization2":self._depol(s,a,b,p,rng)
            elif name=="rz":
                s.mul_(self.phases[a,angle])
            else:
                self._one(s,name,a,angle)
                if p and model=="amplitude_damping" and name in ("h","rx","x"):
                    self._damp(s,a,p,gen)
        return s

    def generators(self,seed):
        return np.random.default_rng(seed),self.t.Generator(device=self.device).manual_seed(seed)

    def sample(self,shots,model,p,rng,gen):
        if shots<1:raise ValueError("shots must be positive")
        t=self.t
        with t.inference_mode():
            s=self.states(shots if p else 1,model,p,rng,gen)
            prob=s.abs().square()
            norm=prob.sum(dim=1)
            tolerance=5e-4 if self.real==t.float32 else 1e-10
            if not bool(t.isfinite(norm).all()) or not bool((norm-1).abs().max()<=tolerance):
                raise RuntimeError("Trajectory normalization failed")
            values=t.multinomial(prob,1 if p else shots,replacement=True,generator=gen).flatten().cpu().tolist()
        return dict(Counter(format(x,f"0{self.n}b")[::-1] for x in values))


def smoke(device):
    """Independent analytic channel checks, including nontrivial jump rates."""
    a=Trajectories(2,[("x",0,None,0.)],device)
    rng,gen=a.generators(42)
    assert a.sample(64,"amplitude_damping",0.,rng,gen)=={"10":64}
    assert a.sample(64,"amplitude_damping",1.,rng,gen)=={"00":64}
    c=a.sample(1024,"amplitude_damping",.5,rng,gen)
    assert set(c)=={"00","10"} and .42<c["00"]/1024<.58
    b=Trajectories(2,[("x",0,None,0.),("cx",0,1,0.)],device)
    rng,gen=b.generators(42)
    assert b.sample(64,"depolarization2",0.,rng,gen)=={"11":64}
    c=b.sample(2048,"depolarization2",.5,rng,gen)
    assert sum(c.values())==2048 and set(c)=={"00","01","10","11"}
    # Four Pauli pairs preserve |11>, including identity; other outcomes
    # each have four nonidentity pairs, hence 4p/15 per other bitstring.
    assert abs(c["11"]/2048-.6)<.045
    assert all(abs(c[k]/2048-2/15)<.04 for k in ("00","01","10"))
