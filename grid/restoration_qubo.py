"""One-hot candidate portfolio QUBO and scenario-weighted policy scoring.

This is a restricted candidate-selection interface, not a direct AC-QUBO.
"""
import math

def policy_score(values,probabilities,risk_weight=0.):
    if len(values)!=len(probabilities) or not values or any(not math.isfinite(x) for x in [*values,*probabilities,risk_weight]) or any(p<0 for p in probabilities) or sum(probabilities)<=0 or not 0<=risk_weight<=1:
        raise ValueError("Invalid scenario weights")
    mean=sum(v*p for v,p in zip(values,probabilities))/sum(probabilities)
    return (1-risk_weight)*mean+risk_weight*min(v for v,p in zip(values,probabilities) if p>0)

def portfolio_qubo(scores):
    if not scores or any(not math.isfinite(s) for s in scores):
        raise ValueError("Finite scores required")
    penalty=2*max(1.,max(abs(s) for s in scores))+1
    return {"linear":[-s-penalty for s in scores],
            "quadratic":[(i,j,2*penalty) for i in range(len(scores)) for j in range(i+1,len(scores))],
            "constant":penalty,"penalty":penalty}
