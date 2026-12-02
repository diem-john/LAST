import itertools
import numpy as np
from grid.accelerated_qubo import energy,penalty,ising

def test_penalty():
    l=np.array([-2.,1.,0.]);q=np.zeros((3,3));q[0,1]=-3
    a,b=penalty(l,q,2)
    assert sum(min(itertools.product([0,1],repeat=3),key=lambda x:energy(x,a,b)))==2

def test_ising():
    l=np.array([1.,2.,3.]);q=np.triu(np.ones((3,3)),1)
    h,j=ising(l,q)
    offsets=[]
    for x in itertools.product([0,1],repeat=3):
        z=1-2*np.array(x)
        offsets.append(energy(x,l,q)-h@z-z@j@z)
    assert np.ptp(offsets)<1e-10
