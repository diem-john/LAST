"""HiGHS MILP baselines: exact QUBO linearization and lossless LinDistFlow.

The grid model proposes topologies, not AC-certified dispatch. Both methods
must pass the existing joint nonlinear evaluator before incumbent replacement.
"""
import math
from itertools import combinations
import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix


class Model:
    def __init__(self):
        self.lo, self.hi, self.integrality, self.cost = [], [], [], []
        self.rows, self.lb, self.ub = [], [], []

    def var(self, lo=0., hi=np.inf, binary=False, cost=0.):
        i = len(self.lo)
        self.lo.append(lo)
        self.hi.append(hi)
        self.integrality.append(int(binary))
        self.cost.append(cost)
        return i

    def row(self, terms, lo=-np.inf, hi=np.inf):
        self.rows.append(dict(terms))
        self.lb.append(lo)
        self.ub.append(hi)

    def eq(self, terms, rhs):
        self.row(terms, rhs, rhs)

    def solve(self, seconds):
        rr, cc, vv = [], [], []
        for i, row in enumerate(self.rows):
            for j, v in row.items():
                if v:
                    rr.append(i)
                    cc.append(j)
                    vv.append(v)
        matrix = coo_matrix((vv, (rr, cc)),
                            shape=(len(self.rows), len(self.lo))).tocsc()
        return milp(np.asarray(self.cost), integrality=np.asarray(self.integrality),
                    bounds=Bounds(self.lo, self.hi),
                    constraints=LinearConstraint(matrix, self.lb, self.ub),
                    options={"time_limit": float(seconds), "mip_rel_gap": 0.0})


def exclude(model, x, candidate):
    """No-good cut excluding one physical bitstring, including empty set."""
    chosen = set(candidate)
    model.row({v: -1. if i in chosen else 1. for i, v in enumerate(x)},
              lo=1-len(chosen))


def qubo_model(linear, quad, m, budget):
    """Exact linearization of the physical QUBO, whose dummy bits cost zero."""
    l, q = np.asarray(linear), np.asarray(quad)
    if len(l) != m+budget or q.shape != (len(l), len(l)):
        raise ValueError("Unexpected encoded QUBO dimensions")
    if np.any(l[m:]) or np.any(q[m:, :]) or np.any(q[:, m:]):
        raise ValueError("Dummy variables must have zero cost")
    if np.any(np.tril(q)):
        raise ValueError("Expected strictly upper-triangular quadratic matrix")
    model = Model()
    x = [model.var(0, 1, True, l[i]) for i in range(m)]
    model.row({v: 1 for v in x}, hi=budget)
    for i, j in combinations(range(m), 2):
        if q[i, j] == 0:
            continue
        w = model.var(0, 1, cost=q[i, j])
        model.row({w: 1, x[i]: -1}, hi=0)
        model.row({w: 1, x[j]: -1}, hi=0)
        model.row({w: 1, x[i]: -1, x[j]: -1}, lo=-1)
    return model, x


def grid_model(case, failed, selected, limits, resources, hours, budget):
    """Lossless balanced LinDistFlow, radial forest, main/island connectivity.

    All connected main-grid loads are mandatory (matching evaluate_joint).
    Island fractions and BESS P/Q are continuous in this proposal model.
    Conservative regular 16-gon approximates apparent-power circles.
    """
    from grid.bess_dispatch import discharge_limit
    from grid.joint_restoration import actions
    if hours <= 0 or budget < 0 or len(set(selected)) != len(selected):
        raise ValueError("Invalid grid MILP settings")
    if not set(selected) <= set(actions(case, failed)):
        raise ValueError("Unknown or failed physical action")
    buses = {b["bus_id"]: b for b in case["bus"]}
    slack = case["base"]["slack_bus"]
    battery = {r["bus_id"]: r for r in resources}
    N = len(buses)
    vmin, vmax = limits["v_min_pu"]**2, limits["v_max_pu"]**2
    kv = case["base"]["v_base_kv_ll"]
    failed = set(failed)
    mod = Model()
    x = [mod.var(0, 1, True, cost=1e-4) for _ in selected]
    switches = dict(zip(selected, x))
    mod.row({v: 1 for v in x}, hi=budget)
    y, g, root, depth, alpha, v, gp, gq = ({ } for _ in range(8))
    incoming = {i: {} for i in buses}
    balp = {i: {} for i in buses}
    balq = {i: {} for i in buses}

    def polygon(p, q, cap, on):
        # Inscribed regular polygon; zero power when off.
        for j in range(16):
            ang = 2*math.pi*(j+.5)/16
            mod.row({p: math.cos(ang), q: math.sin(ang),
                     on: -cap*math.cos(math.pi/16)}, hi=0)

    supply = sum(abs(b["p_kw"])+abs(b["q_kvar"]) for b in buses.values())
    supply += sum(r["s_max_kva"] for r in resources) + 1
    for i, b in buses.items():
        y[i] = mod.var(0, 1, True)
        g[i] = mod.var(0, 1, True)
        root[i] = mod.var(0, 1, True)
        depth[i] = mod.var(0, N-1)
        alpha[i] = mod.var(0, 1, cost=-b["p_kw"])
        v[i] = mod.var(0, vmax)
        mod.row({g[i]: 1, y[i]: -1}, hi=0)
        mod.row({alpha[i]: 1, g[i]: -1}, lo=0)
        mod.row({alpha[i]: 1, y[i]: -1}, hi=0)
        mod.row({v[i]: 1, y[i]: -vmin}, lo=0)
        mod.row({v[i]: 1, y[i]: -vmax}, hi=0)
        # Energized roots have a 1 p.u. reference (main and island).
        mod.row({v[i]: 1, root[i]: vmax, y[i]: vmax}, hi=1+2*vmax)
        mod.row({v[i]: 1, root[i]: -vmax, y[i]: -vmax}, lo=1-2*vmax)
        balp[i][alpha[i]] = -b["p_kw"]
        balq[i][alpha[i]] = -b["q_kvar"]
        if i == slack:
            for flag in (y[i], g[i], root[i]):
                mod.eq({flag: 1}, 1)
            mod.eq({v[i]: 1}, case["base"]["slack_voltage_pu"]**2)
            gp[i] = mod.var(-supply, supply)
            gq[i] = mod.var(-supply, supply)
        else:
            mod.row({g[i]: 1, root[i]: 1}, hi=1)
            r = battery.get(i)
            if not r or not r.get("grid_forming", False):
                mod.row({y[i]: 1, root[i]: 1}, hi=1)
            if r:
                cap = discharge_limit(r, hours)
                gp[i] = mod.var(0, cap)
                gq[i] = mod.var(-r["s_max_kva"], r["s_max_kva"])
                mod.row({gp[i]: 1, y[i]: -cap}, hi=0)
                # Only a grid-forming root may absorb reactive power.
                mod.row({gq[i]: 1, root[i]: r["s_max_kva"]}, lo=0)
                polygon(gp[i], gq[i], r["s_max_kva"], y[i])
        if i in gp:
            balp[i][gp[i]] = 1
            balq[i][gq[i]] = 1

    for b in case["branch"]:
        bid, i, j = b["branch_id"], b["from_bus"], b["to_bus"]
        normal = b["status"] == "closed" and b["in_service"]
        tie = b["status"] in {"open", "normally_open_tie"}
        if bid in failed or not (normal or tie):
            continue
        action = ("open" if normal else "close", bid)
        if not normal and action not in switches:
            continue
        z = mod.var(0, 1, True)
        if action in switches:
            mod.eq({z: 1, switches[action]: 1 if normal else -1},
                   int(normal))
        else:
            mod.eq({z: 1}, 1)
        # Orient every closed edge, including de-energized components.
        ij, ji = mod.var(0, 1, True), mod.var(0, 1, True)
        mod.eq({ij: 1, ji: 1, z: -1}, 0)
        incoming[j][ij] = 1
        incoming[i][ji] = 1
        mod.row({depth[j]: 1, depth[i]: -1, ij: -N}, lo=1-N)
        mod.row({depth[i]: 1, depth[j]: -1, ji: -N}, lo=1-N)
        # Closed edges share source class and energized status.
        for flag in (y, g):
            mod.row({flag[i]: 1, flag[j]: -1, z: 1}, hi=1)
            mod.row({flag[j]: 1, flag[i]: -1, z: 1}, hi=1)
        rating = b.get("rate_mva")
        if rating is None:
            rating = limits["normal_rating_mva" if normal else "tie_rating_mva"]
        cap = 1000*rating
        p, q = mod.var(-cap, cap), mod.var(-cap, cap)
        polygon(p, q, cap, z)
        polygon(p, q, cap, y[i])
        balp[i][p], balp[j][p] = -1, 1
        balq[i][q], balq[j][q] = -1, 1
        # Squared voltage lossless LinDistFlow, P/Q in kW/kVAr.
        terms = {v[j]: 1, v[i]: -1,
                 p: 2*b["r_ohm"]/(1000*kv**2),
                 q: 2*b["x_ohm"]/(1000*kv**2)}
        mod.row({**terms, z: vmax}, hi=vmax)
        mod.row({**terms, z: -vmax}, lo=-vmax)
    for i in buses:
        mod.eq({**incoming[i], root[i]: 1}, 1)
        mod.eq(balp[i], 0)
        mod.eq(balq[i], 0)
    return mod, x


def proposals(model, x, initial, limit, seconds):
    """Yield distinct feasible MILP incumbents; report each solve's status/gap.

    A time-limited solver incumbent is allowed, but never called optimal.
    The model is mutated by exclusions, so construct it once per run.
    """
    exclude(model, x, initial)
    seen = {tuple(initial)}
    for _ in range(limit):
        result = model.solve(seconds)
        diagnostics = dict(status=int(result.status), message=str(result.message),
                           objective=None if result.fun is None else float(result.fun),
                           mip_gap=getattr(result, "mip_gap", None),
                           mip_dual_bound=getattr(result, "mip_dual_bound", None),
                           mip_node_count=getattr(result, "mip_node_count", None))
        if result.x is None:
            yield None, diagnostics
            return
        values = np.asarray(result.x)[x]
        if np.any(np.abs(values-np.round(values)) > 1e-5):
            raise RuntimeError("MILP returned nonintegral switching decisions")
        candidate = tuple(np.flatnonzero(values > .5).tolist())
        if candidate in seen:
            raise RuntimeError("MILP repeated an excluded configuration")
        seen.add(candidate)
        exclude(model, x, candidate)
        yield candidate, diagnostics
