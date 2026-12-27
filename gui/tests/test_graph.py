import random

from kigit_gui.graph import Row, layout


def test_straight_line():
    commits = [("a", ["b"]), ("b", ["c"]), ("c", [])]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0),), 1),
        Row(0, 0, ((0, 0, 0),), ((0, 0, 0),), 1),
        Row(0, 0, ((0, 0, 0),), (), 1),
    ]


def test_branch_with_merge():
    commits = [
        ("m", ["a", "b"]),
        ("a", ["c"]),
        ("b", ["c"]),
        ("c", []),
    ]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0), (0, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 1, 1)), ((1, 1, 1), (0, 0, 0)), 2),
        Row(1, 1, ((0, 0, 0), (1, 1, 1)), ((0, 0, 0), (1, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 0, 1)), (), 2),
    ]


def test_two_tips_sharing_a_parent():
    commits = [("a", ["c"]), ("b", ["c"]), ("c", [])]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0),), 1),
        Row(1, 1, ((0, 0, 0),), ((0, 0, 0), (1, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 0, 1)), (), 2),
    ]


def test_parent_not_in_list():
    commits = [("a", ["b"]), ("b", ["ghost"]), ("c", [])]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0),), 1),
        Row(0, 0, ((0, 0, 0),), ((0, 0, 0),), 1),
        Row(1, 1, ((0, 0, 0),), ((0, 0, 0),), 2),
    ]


def test_octopus_merge():
    commits = [("m", ["a", "b", "c"])]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0), (0, 1, 1), (0, 2, 2)), 3),
    ]


def test_two_unrelated_roots():
    commits = [("a", []), ("b", [])]
    assert layout(commits) == [
        Row(0, 0, (), (), 1),
        Row(0, 1, (), (), 1),
    ]


def test_freed_lane_reused_by_later_tip():
    commits = [
        ("m", ["a", "b"]),
        ("a", []),
        ("c", []),
        ("b", []),
    ]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0), (0, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 1, 1)), ((1, 1, 1),), 2),
        Row(0, 2, ((1, 1, 1),), ((1, 1, 1),), 2),
        Row(1, 1, ((1, 1, 1),), (), 2),
    ]


def test_merge_second_parent_already_awaited():
    commits = [
        ("m", ["a", "p"]),
        ("a", ["c", "p"]),
        ("c", []),
        ("p", []),
    ]
    assert layout(commits) == [
        Row(0, 0, (), ((0, 0, 0), (0, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 1, 1)), ((1, 1, 1), (0, 0, 0), (0, 1, 1)), 2),
        Row(0, 0, ((0, 0, 0), (1, 1, 1)), ((1, 1, 1),), 2),
        Row(1, 1, ((1, 1, 1),), (), 2),
    ]


def test_empty():
    assert layout([]) == []


def test_random_dags_keep_lane_invariant():
    rng = random.Random(1)
    for _ in range(200):
        count = rng.randint(1, 25)
        commits = []
        for i in range(count):
            later = [f"c{j}" for j in range(i + 1, count)]
            parent_count = rng.randint(0, min(3, len(later)))
            commits.append((f"c{i}", rng.sample(later, parent_count)))
        rows = layout(commits)
        assert len(rows) == count
        for row in rows:
            assert row.width >= row.lane + 1
            for from_lane, to_lane, _ in row.top + row.bottom:
                assert 0 <= from_lane < row.width
                assert 0 <= to_lane < row.width
        for k in range(count - 1):
            ends = {(to_lane, color) for _, to_lane, color in rows[k].bottom}
            starts = {(from_lane, color) for from_lane, _, color in rows[k + 1].top}
            assert ends == starts
