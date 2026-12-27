"""Lanes for the commit list's branch graph: which column each commit's dot is
in, and the lines through its row. Drawing is app.py's job."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Row:
    lane: int   # the commit's dot
    color: int  # its lane's colour number (never wrapped)
    top: tuple[tuple[int, int, int], ...]     # (from lane, to lane, colour): the row's top edge to its middle
    bottom: tuple[tuple[int, int, int], ...]  # (from lane, to lane, colour): its middle to the bottom edge
    width: int  # lanes this row uses


def layout(commits: list[tuple[str, list[str]]]) -> list[Row]:
    """Assign lanes and colours to commits, top first."""
    lanes: list[tuple[str, int] | None] = []
    rows: list[Row] = []
    next_color = 0

    for commit, parents in commits:
        occupied_before = [slot is not None for slot in lanes]
        mine = [i for i, slot in enumerate(lanes) if slot is not None and slot[0] == commit]
        if mine:
            dot = mine[0]
            color = lanes[dot][1]  # type: ignore[index]
        else:
            dot = next((i for i, slot in enumerate(lanes) if slot is None), None)
            if dot is None:
                dot = len(lanes)
                lanes.append(None)
            color = next_color
            next_color += 1

        mine_set = set(mine)
        top: list[tuple[int, int, int]] = []
        for i, slot in enumerate(lanes):
            if slot is None:
                continue
            if i in mine_set:
                top.append((i, dot, slot[1]))
            else:
                top.append((i, i, slot[1]))

        for i in mine:
            lanes[i] = None

        unique_parents: list[str] = []
        seen: set[str] = set()
        for parent in parents:
            if parent not in seen:
                seen.add(parent)
                unique_parents.append(parent)

        parent_lanes: list[tuple[int, int]] = []
        if unique_parents:
            first = unique_parents[0]
            lanes[dot] = (first, color)
            parent_lanes.append((dot, color))
            for parent in unique_parents[1:]:
                found = None
                found_color = 0
                for i, slot in enumerate(lanes):
                    if slot is not None and slot[0] == parent:
                        found = i
                        found_color = slot[1]
                        break
                if found is None:
                    found = next((i for i, slot in enumerate(lanes) if slot is None and i != dot), None)
                    if found is None:
                        found = len(lanes)
                        lanes.append(None)
                    found_color = next_color
                    next_color += 1
                    lanes[found] = (parent, found_color)
                parent_lanes.append((found, found_color))

        bottom: list[tuple[int, int, int]] = []
        for i, was_occupied in enumerate(occupied_before):
            if was_occupied and i not in mine_set:
                slot = lanes[i]
                if slot is not None:
                    bottom.append((i, i, slot[1]))
        for parent_lane, parent_color in parent_lanes:
            bottom.append((dot, parent_lane, parent_color))

        used = [dot]
        for from_lane, to_lane, _ in top:
            used.extend((from_lane, to_lane))
        for from_lane, to_lane, _ in bottom:
            used.extend((from_lane, to_lane))
        width = max(used) + 1
        rows.append(Row(dot, color, tuple(top), tuple(bottom), width))

        while lanes and lanes[-1] is None:
            lanes.pop()

    return rows
