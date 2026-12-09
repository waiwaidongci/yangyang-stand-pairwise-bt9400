"""Estimate comparative priorities from repeated music-stand repair decisions."""

from collections import Counter, defaultdict

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from sklearn.metrics import log_loss

from src.domain.numeric import number


SEED = 524
HOLDOUT_SPLITS = 12
HOLDOUT_TEST_FRACTION = 0.22


def read_profiles(rows):
    profiles = {}
    for row in rows:
        if row["left_stand"] == row["right_stand"]:
            raise ValueError("Each comparison must identify two different stands.")
        for side in ("left", "right"):
            stand = row[f"{side}_stand"]
            profile = row[f"{side}_section"], row[f"{side}_rehearsal_hours"]
            if stand in profiles and profiles[stand] != profile:
                raise ValueError(f"Conflicting rehearsal schedule or section for stand {stand}.")
            profiles[stand] = profile
    if not 5 <= len(profiles) <= 80:
        raise ValueError("Record comparisons among 5 to 80 distinct music stands.")
    return profiles


def fit(positions, observed, stand_count, shrinkage):
    if len(set(observed)) != 2:
        raise ValueError("Both left-first and right-first decisions are required in the fit.")
    left, right = positions.T

    def objective(scores):
        margin = scores[left] - scores[right]
        cost = np.sum(np.logaddexp(0.0, margin) - observed * margin)
        residual = expit(margin) - observed
        gradient = shrinkage * scores
        np.add.at(gradient, left, residual)
        np.add.at(gradient, right, -residual)
        return cost + 0.5 * shrinkage * np.sum(scores ** 2), gradient

    fit_result = minimize(objective, np.zeros(stand_count), jac=True, method="L-BFGS-B")
    if not fit_result.success:
        raise ValueError("The paired comparison model could not reach a stable optimum.")
    return fit_result.x - fit_result.x.mean()


def check_connected(pairs, stands):
    graph = defaultdict(set)
    for left, right in pairs:
        graph[left].add(right)
        graph[right].add(left)
    visited = set()
    open_nodes = [stands[0]]
    while open_nodes:
        node = open_nodes.pop()
        if node not in visited:
            visited.add(node)
            open_nodes.extend(graph[node] - visited)
    if len(visited) != len(stands):
        raise ValueError("The compared stands must form a connected ranking graph.")


def canonical_pair_groups(rows):
    """Assign every unordered stand pair a stable group id.

    Group order follows first appearance in the observation-id sorted evidence
    rather than lexicographic ordering of the stand labels.  When the stands are
    officially renumbered but no evidence changes, the same physical pairs keep
    the same group ids and therefore the same holdout partition; the reported
    gate statistic cannot drift with the new numbering.
    """
    ordered = sorted(rows, key=lambda row: row["id"])
    group_by_pair = {}
    row_groups = []
    for row in ordered:
        pair_key = frozenset((row["left_stand"], row["right_stand"]))
        group_id = group_by_pair.get(pair_key)
        if group_id is None:
            group_id = len(group_by_pair)
            group_by_pair[pair_key] = group_id
        row_groups.append(group_id)
    return ordered, np.asarray(row_groups, dtype=np.int64), len(group_by_pair)


def canonical_holdout_splits(row_groups, group_count):
    """Deterministic group-level holdout candidates (fixed seed, 22% groups).

    Mirrors the group shuffle proportions used before, but permutes the
    rename-stable canonical group ids instead of lexicographically sorted pair
    labels, so the chosen split is invariant to stand renumbering.
    """
    rng = np.random.RandomState(SEED)
    holdout_group_count = max(1, int(np.ceil(HOLDOUT_TEST_FRACTION * group_count)))
    for _ in range(HOLDOUT_SPLITS):
        permutation = rng.permutation(group_count)
        holdout_groups = set(permutation[:holdout_group_count].tolist())
        holdout_mask = np.asarray([int(group in holdout_groups) for group in row_groups], dtype=bool)
        yield np.flatnonzero(~holdout_mask), np.flatnonzero(holdout_mask)


def evaluate(rows, params):
    ordered, group_ids, group_count = canonical_pair_groups(rows)
    profiles = read_profiles(ordered)
    # First-appearance order is a structural ordering of the evidence and is
    # unchanged by a pure renumbering; this also keeps every numeric array in
    # exactly the same column order across old and new codes.
    stands = list(profiles)
    index = {stand: offset for offset, stand in enumerate(stands)}
    pairs = [(r["left_stand"], r["right_stand"]) for r in ordered]
    if group_count < 12:
        raise ValueError("Record at least twelve distinct unordered comparison pairs.")
    positions = np.asarray([(index[left], index[right]) for left, right in pairs])
    observed = np.asarray([r["left_first"] for r in ordered])
    check_connected(pairs, stands)
    for train, holdout in canonical_holdout_splits(group_ids, group_count):
        try:
            check_connected([pairs[pos] for pos in train], stands)
        except ValueError:
            continue
        if len(set(observed[train])) == 2:
            break
    else:
        raise ValueError("Each stand needs enough distinct partners for a connected pair holdout.")

    holdout_coefficients = fit(positions[train], observed[train], len(stands), params.shrinkage)
    left, right = positions[holdout].T
    holdout_prob = expit(holdout_coefficients[left] - holdout_coefficients[right])
    coefficients = fit(positions, observed, len(stands), params.shrinkage)
    partners = defaultdict(set)
    for left, right in pairs:
        partners[left].add(right)
        partners[right].add(left)
    comparisons = Counter(stand for pair in pairs for stand in pair)
    records = []
    for stand, coefficient in zip(stands, coefficients):
        section, hours = profiles[stand]
        probability = number(expit(coefficient))
        records.append({
            "id": stand, "section": section, "next_rehearsal_hours": hours,
            "repair_priority_probability": probability, "partner_stands": len(partners[stand]),
            "decisions_count": comparisons[stand], "review": bool(len(partners[stand]) < 3 or comparisons[stand] < 5),
        })
    records.sort(key=lambda row: (-row["repair_priority_probability"], row["id"]))
    return {
        "metrics": {"holdout_pair_log_loss": number(log_loss(observed[holdout], holdout_prob, labels=[0, 1])),
                    "holdout_half_probability_loss": number(-np.log(0.5)),
                    "holdout_pair_accuracy": number(np.mean((holdout_prob > .5) == observed[holdout]))},
        "diagnostics": {"fit_unordered_pairs": len({group_ids[pos] for pos in train}),
                        "holdout_unordered_pairs": len({group_ids[pos] for pos in holdout}),
                        "holdout_decisions": len(holdout), "ranked_stands": len(stands),
                        "centered_score_shrinkage": params.shrinkage},
        "records": records,
    }
