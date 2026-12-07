"""Deterministic metro-lane and branch-color assignment for commit DAGs."""

from collections.abc import Sequence


def _allocate_lane(
    active_lanes: list[str | None],
    lane_colors: list[int],
    target_sha: str,
    color: int,
) -> int:
    """Assign ``target_sha`` to the lowest free lane slot, or append a new lane."""
    for idx, occupant in enumerate(active_lanes):
        if occupant is None:
            active_lanes[idx] = target_sha
            lane_colors[idx] = color
            return idx
    active_lanes.append(target_sha)
    lane_colors.append(color)
    return len(active_lanes) - 1


def compute_metro_lanes(
    commits: Sequence[dict],
    parents_map: dict[str, list[str]],
) -> dict[str, tuple[int, int, int]]:
    """Map each commit SHA in topological order to ``(row_index, lane_index, color_index)``."""
    commit_shas = {c["sha"] for c in commits}
    active_lanes: list[str | None] = []
    lane_colors: list[int] = []
    next_color = 1
    result: dict[str, tuple[int, int, int]] = {}

    for row_index, commit in enumerate(commits):
        sha = commit["sha"]
        matching = [idx for idx, occupant in enumerate(active_lanes) if occupant == sha]

        if matching:
            lane_index = matching[0]
            color_index = lane_colors[lane_index]
            for extra_idx in matching[1:]:
                active_lanes[extra_idx] = None
        else:
            if row_index == 0:
                color_index = 0
            else:
                color_index = next_color
                next_color += 1
            lane_index = _allocate_lane(active_lanes, lane_colors, sha, color_index)

        raw_parents = parents_map.get(sha, ())
        if not raw_parents:
            active_lanes[lane_index] = None
            result[sha] = (row_index, lane_index, color_index)
            continue

        p1 = raw_parents[0]
        if p1 in commit_shas:
            existing_p1 = next(
                (idx for idx, occupant in enumerate(active_lanes) if occupant == p1 and idx != lane_index),
                None,
            )
            if existing_p1 is not None:
                if existing_p1 < lane_index:
                    active_lanes[lane_index] = None
                else:
                    # Prefer the lower (more central) lane for the converging ancestor.
                    active_lanes[existing_p1] = None
                    active_lanes[lane_index] = p1
                    lane_colors[lane_index] = color_index
            else:
                active_lanes[lane_index] = p1
                lane_colors[lane_index] = color_index
        else:
            active_lanes[lane_index] = None

        # Propagate distinct colors along p2+ merged side-branch lineages.
        for side_parent in raw_parents[1:]:
            if side_parent not in commit_shas or side_parent in active_lanes:
                continue
            _allocate_lane(active_lanes, lane_colors, side_parent, next_color)
            next_color += 1

        result[sha] = (row_index, lane_index, color_index)

    return result
