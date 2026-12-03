"""Flow-copy feature — "copier un flow vers un autre projet médaillon, ou en créer un
nouveau". A click on one node in flow-pick mode must resolve to the WHOLE connected pipeline
it belongs to (every ancestor AND every descendant, transitively) — unlike
run_scope._upstream_closure (ancestors only, used to scope an Airflow run), this is a plain
undirected-graph walk with no execution meaning, so it lives here rather than in run_scope.py.
"""
from app.models.medallion import MedallionDataset


def connected_component(datasets: list[MedallionDataset], seed_id: int) -> list[MedallionDataset]:
    """Every dataset reachable from `seed_id` by following upstream_dataset_ids edges in
    EITHER direction — the whole weakly-connected component (import->bronze->silver->gold and
    anything branching off it) `seed_id` belongs to. Mirrors _upstream_closure's iterative-
    stack style, just walking a second, inverted adjacency map too."""
    by_id = {d.id: d for d in datasets}
    downstream_of: dict[int, list[int]] = {}
    for d in datasets:
        for u in d.upstream_dataset_ids or []:
            downstream_of.setdefault(u, []).append(d.id)

    visited: set[int] = set()
    stack = [seed_id]
    while stack:
        did = stack.pop()
        if did in visited or did not in by_id:
            continue
        visited.add(did)
        stack.extend(by_id[did].upstream_dataset_ids or [])
        stack.extend(downstream_of.get(did, []))
    return [by_id[i] for i in visited]
