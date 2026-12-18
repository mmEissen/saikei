import math
import re

import pytest

from saikei import layout, models


def _nodes(*specs: tuple[int, int | None, int]) -> list[layout.Node]:
    return [
        layout.Node(id=i, parent_id=p, title=f"G{i}", status=models.Status.TODO, rank=r)
        for i, p, r in specs
    ]


def _by_id(tree: layout.Tree) -> dict[int, layout.PlacedBranch]:
    return {branch.id: branch for branch in tree.branches}


def _end_point(d: str) -> tuple[float, float]:
    """Where an incoming edge ends: its last horizontal move, at the y of its last point."""
    numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", d)]
    last_h = float(re.findall(r"H(-?\d+(?:\.\d+)?)", d)[-1])
    return last_h, numbers[-2]


def _incoming(tree: layout.Tree, branch_id: int) -> str:
    [edge] = [e for e in tree.edges if e.child_id == branch_id]
    return edge.d


# rows top to bottom: 4, 6, 5, A(2), B(3), root(1) — B's child 6 sits between A's children
INTERLEAVE = _nodes(
    (1, None, 0), (2, 1, -3), (3, 1, -2), (4, 2, -6), (5, 2, -4), (6, 3, -5)
)


class TestLayoutTree:
    def test_happy_path(self) -> None:
        nodes = _nodes((1, None, 0), (2, 1, -2), (3, 1, -1))

        tree = layout.layout_tree(nodes)

        branches = _by_id(tree)
        assert {i: g.row for i, g in branches.items()} == {2: 0, 3: 1, 1: 2}
        assert (branches[1].col, branches[2].col, branches[3].col) == (0, 1, 1)
        assert branches[2].label == "G2 #2"
        assert branches[2].title == "G2"
        assert branches[1].is_root and not branches[2].is_root
        for branch in branches.values():
            assert branch.x == layout.PAD + branch.col * layout.COL
            assert branch.y == layout.PAD + branch.row * layout.ROW + layout.ROW / 2

    def test_root_means_no_parent(self) -> None:
        # A subtree laid out alone (a compost entry): its top keeps its parent id.
        nodes = _nodes((7, 1, 3), (8, 7, 1), (9, 7, 2))

        tree = layout.layout_tree(nodes)

        branches = _by_id(tree)
        assert not any(branch.is_root for branch in branches.values())
        assert branches[7].row == 2
        assert {edge.child_id for edge in tree.edges} >= {8, 9}

    def test_ties_share_a_row(self) -> None:
        nodes = _nodes((1, None, 0), (2, 1, -1), (3, 1, -1))

        branches = _by_id(layout.layout_tree(nodes))

        assert branches[2].row == branches[3].row
        assert branches[3].col > branches[2].col + layout.label_columns(
            branches[2].label
        )

    def test_tied_siblings_enter_from_below(self) -> None:
        nodes = _nodes((1, None, 0), (2, 1, -1), (3, 1, -1))

        tree = layout.layout_tree(nodes)

        branches = _by_id(tree)
        gap_below = f"{branches[2].y + layout.ROW / 2:g}"
        for branch_id in (2, 3):
            d = _incoming(tree, branch_id)
            assert gap_below in re.findall(r"-?\d+(?:\.\d+)?", d)
            assert _end_point(d) == (
                branches[branch_id].x - layout.NODE / 2,
                branches[branch_id].y,
            )

    def test_every_edge_ends_at_child_left_edge(self) -> None:
        tree = layout.layout_tree(INTERLEAVE)

        branches = _by_id(tree)
        for branch in branches.values():
            if branch.is_root:
                continue
            assert _end_point(_incoming(tree, branch.id)) == (
                branch.x - layout.NODE / 2,
                branch.y,
            )

    def test_no_edge_over_squares_or_labels(self) -> None:
        tree = layout.layout_tree(INTERLEAVE)

        _assert_layout_rules(tree, INTERLEAVE)

    def test_tie_across_parents_spaced(self) -> None:
        # two parents with one child each, the children tied
        nodes = _nodes((1, None, 0), (2, 1, -2), (3, 1, -1), (4, 2, -3), (5, 3, -3))

        branches = _by_id(layout.layout_tree(nodes))

        first, second = sorted((branches[4], branches[5]), key=lambda g: g.col)
        assert first.row == second.row
        assert second.col > first.col + layout.label_columns(first.label)

    def test_child_below_parent_terminates(self) -> None:
        nodes = _nodes((1, None, 0), (2, 1, 5))

        branches = _by_id(layout.layout_tree(nodes))

        assert set(branches) == {1, 2}

    def test_empty(self) -> None:
        tree = layout.layout_tree([])

        assert tree.branches == ()
        assert tree.edges == ()

    @pytest.mark.xfail(
        strict=True, reason="layout bug: an incoming edge can run over another label"
    )
    def test_edge_not_over_label_of_later_sibling_subtree(self) -> None:
        # smallest tree found where an incoming edge runs over a label
        nodes = _nodes(
            (1, None, 0),
            (2, 1, -2),
            (3, 1, -1),
            (4, 1, -2),
            (5, 1, -2),
            (6, 3, -3),
            (7, 5, -3),
            (8, 6, -4),
            (9, 2, -4),
        )

        tree = layout.layout_tree(nodes)

        _assert_layout_rules(tree, nodes)


def _assert_layout_rules(tree: layout.Tree, nodes: list[layout.Node]) -> None:
    branches = _by_id(tree)
    parent = {n.id: n.parent_id for n in nodes}
    children: dict[int, list[int]] = {}
    for n in nodes:
        if n.parent_id is not None:
            children.setdefault(n.parent_id, []).append(n.id)

    def spans_on(row: int, skip: int) -> list[tuple[int, int, int]]:
        return [
            (g.col, g.col + layout.label_columns(g.label), g.id)
            for g in branches.values()
            if g.row == row and g.id != skip
        ]

    for branch in branches.values():
        if branch.is_root:
            continue
        parent_id = parent[branch.id]
        assert parent_id is not None
        p = branches[parent_id]
        tied = any(
            branches[s].row == branch.row for s in children[p.id] if s != branch.id
        )
        # child above parent
        assert branch.row < p.row
        # trunk corner never inside another branch's square or label
        assert not any(a <= p.col <= b for a, b, _ in spans_on(branch.row, branch.id))
        # single-child incoming edge never runs over another branch's square or label
        assert tied or not any(
            a < branch.col and b > p.col for a, b, _ in spans_on(branch.row, branch.id)
        )
    # no trunk runs through another branch's square
    for parent_id, kids in children.items():
        p = branches[parent_id]
        top = min(branches[k].row for k in kids)
        for g in branches.values():
            assert not (g.col == p.col and top <= g.row < p.row and g.id != parent_id)


def test_label_width_counts_estimate_slot() -> None:
    assert layout.label_columns("") == math.ceil(
        (14 + layout.ESTIMATE_SLOT) / layout.COL
    )
    tree = layout.layout_tree([layout.Node(1, None, "Root", models.Status.TODO, 0)])
    branch = tree.branches[0]
    assert tree.width == (
        branch.x
        + layout.ROOT_NODE / 2
        + 5
        + layout.ESTIMATE_SLOT
        + len(branch.label) * layout.CHAR_WIDTH
        + layout.PAD
    )


def test_layout_keeps_mark() -> None:
    tree = layout.layout_tree(
        [
            layout.Node(1, None, "R", models.Status.TODO, 0),
            layout.Node(2, 1, "A", models.Status.TODO, 1, mark=layout.Mark.NEW),
        ]
    )
    assert {b.id: b.mark for b in tree.branches} == {1: None, 2: layout.Mark.NEW}
