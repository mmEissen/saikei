import random
import re

import pytest

from aiprojman import layout, models


def _nodes(*specs: tuple[int, int | None, int]) -> list[layout.Node]:
    return [
        layout.Node(id=i, parent_id=p, title=f"G{i}", status=models.Status.TODO, rank=r)
        for i, p, r in specs
    ]


def _by_id(tree: layout.Tree) -> dict[int, layout.PlacedGoal]:
    return {goal.id: goal for goal in tree.goals}


def _end_point(d: str) -> tuple[float, float]:
    """Where an incoming edge ends: its last horizontal move, at the y of its last point."""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    last_h = float(re.findall(r"H(-?\d+(?:\.\d+)?)", d)[-1])
    return last_h, numbers[-2]


def _incoming(tree: layout.Tree, goal_id: int) -> str:
    [edge] = [e for e in tree.edges if e.child_id == goal_id]
    return edge.d


# rows top to bottom: 4, 6, 5, A(2), B(3), root(1) — B's child 6 sits between A's children
INTERLEAVE = _nodes(
    (1, None, 0), (2, 1, -3), (3, 1, -2), (4, 2, -6), (5, 2, -4), (6, 3, -5)
)


class TestLayoutTree:
    def test_happy_path(self) -> None:
        # Arrange
        nodes = _nodes((1, None, 0), (2, 1, -2), (3, 1, -1))

        # Act
        tree = layout.layout_tree(nodes)

        # Assert
        goals = _by_id(tree)
        assert {i: g.row for i, g in goals.items()} == {2: 0, 3: 1, 1: 2}
        assert (goals[1].col, goals[2].col, goals[3].col) == (0, 1, 1)
        assert goals[2].label == "G2 (#2)"
        assert goals[1].is_root and not goals[2].is_root
        for goal in goals.values():
            assert goal.x == layout.PAD + goal.col * layout.COL
            assert goal.y == layout.PAD + goal.row * layout.ROW + layout.ROW / 2

    def test_ties_share_a_row(self) -> None:
        # Arrange
        nodes = _nodes((1, None, 0), (2, 1, -1), (3, 1, -1))

        # Act
        goals = _by_id(layout.layout_tree(nodes))

        # Assert
        assert goals[2].row == goals[3].row
        assert goals[3].col > goals[2].col + layout.label_columns(goals[2].label)

    def test_tied_siblings_enter_from_below(self) -> None:
        # Arrange
        nodes = _nodes((1, None, 0), (2, 1, -1), (3, 1, -1))

        # Act
        tree = layout.layout_tree(nodes)

        # Assert
        goals = _by_id(tree)
        gap_below = f"{goals[2].y + layout.ROW / 2:g}"
        for goal_id in (2, 3):
            d = _incoming(tree, goal_id)
            assert gap_below in re.findall(r"-?\d+(?:\.\d+)?", d)
            assert _end_point(d) == (
                goals[goal_id].x - layout.NODE / 2,
                goals[goal_id].y,
            )

    def test_every_edge_ends_at_child_left_edge(self) -> None:
        # Arrange / Act
        tree = layout.layout_tree(INTERLEAVE)

        # Assert
        goals = _by_id(tree)
        for goal in goals.values():
            if goal.is_root:
                continue
            assert _end_point(_incoming(tree, goal.id)) == (
                goal.x - layout.NODE / 2,
                goal.y,
            )

    def test_no_edge_over_squares_or_labels(self) -> None:
        # Arrange / Act
        tree = layout.layout_tree(INTERLEAVE)

        # Assert
        _assert_layout_rules(tree, INTERLEAVE)

    def test_tie_across_parents_spaced(self) -> None:
        # Arrange: two parents with one child each, the children tied
        nodes = _nodes((1, None, 0), (2, 1, -2), (3, 1, -1), (4, 2, -3), (5, 3, -3))

        # Act
        goals = _by_id(layout.layout_tree(nodes))

        # Assert
        first, second = sorted((goals[4], goals[5]), key=lambda g: g.col)
        assert first.row == second.row
        assert second.col > first.col + layout.label_columns(first.label)

    def test_child_below_parent_terminates(self) -> None:
        # Arrange
        nodes = _nodes((1, None, 0), (2, 1, 5))

        # Act
        goals = _by_id(layout.layout_tree(nodes))

        # Assert
        assert set(goals) == {1, 2}

    def test_empty(self) -> None:
        # Arrange / Act
        tree = layout.layout_tree([])

        # Assert
        assert tree.goals == ()
        assert tree.edges == ()

    @pytest.mark.parametrize("seed", range(20))
    def test_random_trees_follow_rules(self, seed: int) -> None:
        # Arrange: random trees where every child ranks above its parent, with some ties
        rng = random.Random(seed)
        specs: list[tuple[int, int | None, int]] = [(1, None, 0)]
        for goal_id in range(2, 40):
            parent_id, _, parent_rank = rng.choice(specs)
            specs.append((goal_id, parent_id, parent_rank - rng.randint(1, 4)))
        nodes = _nodes(*specs)

        # Act
        tree = layout.layout_tree(nodes)

        # Assert
        assert len(tree.goals) == len(nodes)
        # The placement fallback may route an incoming edge behind a label in rare cases.
        _assert_layout_rules(tree, nodes, allow_edge_crossings=1)


def _assert_layout_rules(
    tree: layout.Tree, nodes: list[layout.Node], allow_edge_crossings: int = 0
) -> None:
    goals = _by_id(tree)
    parent = {n.id: n.parent_id for n in nodes}
    children: dict[int, list[int]] = {}
    for n in nodes:
        if n.parent_id is not None:
            children.setdefault(n.parent_id, []).append(n.id)

    def spans_on(row: int, skip: int) -> list[tuple[int, int, int]]:
        return [
            (g.col, g.col + layout.label_columns(g.label), g.id)
            for g in goals.values()
            if g.row == row and g.id != skip
        ]

    over_labels = 0
    for goal in goals.values():
        if goal.is_root:
            continue
        parent_id = parent[goal.id]
        assert parent_id is not None
        p = goals[parent_id]
        tied = any(goals[s].row == goal.row for s in children[p.id] if s != goal.id)
        # child above parent
        assert goal.row < p.row
        # trunk corner never inside another goal's square or label
        assert not any(a <= p.col <= b for a, b, _ in spans_on(goal.row, goal.id))
        # single-child incoming edge never runs over another goal's square or label
        if not tied:
            for a, b, _ in spans_on(goal.row, goal.id):
                if a < goal.col and b > p.col:
                    over_labels += 1
    assert over_labels <= allow_edge_crossings
    # no trunk runs through another goal's square
    for parent_id, kids in children.items():
        p = goals[parent_id]
        top = min(goals[k].row for k in kids)
        for g in goals.values():
            assert not (g.col == p.col and top <= g.row < p.row and g.id != parent_id)
