"""Branch tree layout: rows by priority, columns by a grid search, orthogonal edges.

A port of the reference mockup (``docs/mockups/goal-tree.html``); the rules are in
``Notes.md`` ("Decisions (from mockups)"). Pure data in, pure data out: no SVG markup.
"""

import collections.abc
import dataclasses
import enum
import math

from saikei import models

ROW = 15
COL = 14
NODE = 9
ROOT_NODE = 13
PAD = 20
RADIUS = 4
CHAR_WIDTH = 5.6
ESTIMATE_SLOT = 12
"""Fixed width of the estimate pie (or dash) between square and title."""
OWNED_SLOT = 14
"""Width of the owned badge after the id."""

# Grid cell markers.
_SQUARE = "S"
_LABEL = "L"
_STEM = "V"
_EDGE = "H"


class Mark(enum.StrEnum):
    """How a pending proposal changes a branch."""

    NEW = "new"
    MOVED = "moved"
    CHANGED = "changed"
    PRUNED = "pruned"


@dataclasses.dataclass(frozen=True)
class Node:
    id: int
    parent_id: int | None
    title: str
    status: models.Status
    rank: int
    awaiting: bool = False
    """Whether the agent waits for the user's reply on one of the branch's threads."""
    estimate: models.Size | None = None
    owned: bool = False
    mark: Mark | None = None


@dataclasses.dataclass(frozen=True)
class PlacedBranch:
    id: int
    parent_id: int | None
    row: int
    col: int
    x: float
    """Centre of the branch's square."""
    y: float
    title: str
    label: str
    """Title and id, as shown: ``Title #id``."""
    status: models.Status
    is_root: bool
    awaiting: bool = False
    estimate: models.Size | None = None
    owned: bool = False
    mark: Mark | None = None


@dataclasses.dataclass(frozen=True)
class Edge:
    child_id: int | None
    """The branch this path enters, or None for a stem."""
    d: str
    """SVG path data."""


@dataclasses.dataclass(frozen=True)
class Tree:
    branches: tuple[PlacedBranch, ...]
    edges: tuple[Edge, ...]
    width: float
    height: float
    crossings: int


def _label_width(label: str, *, owned: bool) -> float:
    """Pixels from the estimate slot's start to the label's end."""
    return ESTIMATE_SLOT + len(label) * CHAR_WIDTH + (OWNED_SLOT if owned else 0)


def label_columns(label: str, *, owned: bool = False) -> int:
    """Grid columns a branch's label occupies to the right of its square."""
    return math.ceil((14 + _label_width(label, owned=owned)) / COL)


def _label(node: Node) -> str:
    return f"{node.title} #{node.id}"


def _x(col: int) -> float:
    return PAD + col * COL


def _y(row: int) -> float:
    return PAD + row * ROW + ROW / 2


def _n(value: float) -> str:
    return f"{value:g}"


class _Grid:
    def __init__(self) -> None:
        self.cells: dict[tuple[int, int], str] = {}
        self.crossings = 0

    def at(self, row: int, col: int) -> str | None:
        return self.cells.get((row, col))

    def width(self) -> int:
        return max((col for _, col in self.cells), default=0) + 1


def layout_tree(nodes: collections.abc.Sequence[Node]) -> Tree:
    """Place every branch and route every edge.

    Branches whose parent is not in ``nodes`` are laid out as roots. Data that breaks the
    ordering rules (a child ranked below its parent) is still placed; its edge runs down.
    """
    if not nodes:
        return Tree((), (), PAD * 2, PAD * 2, 0)

    by_id = {node.id: node for node in nodes}
    rows = {
        rank: index for index, rank in enumerate(sorted({node.rank for node in nodes}))
    }
    row_of = {node.id: rows[node.rank] for node in nodes}
    kids: dict[int, list[Node]] = {node.id: [] for node in nodes}
    roots: list[Node] = []
    for node in nodes:
        if node.parent_id in by_id:
            kids[node.parent_id].append(node)  # type: ignore[index]  # narrowed by `in by_id`
        else:
            roots.append(node)
    for siblings in kids.values():
        siblings.sort(key=lambda n: (row_of[n.id], n.id))
    roots.sort(key=lambda n: (row_of[n.id], n.id))

    def from_below(node: Node) -> bool:
        if node.parent_id not in by_id:
            return False
        return any(
            s.id != node.id and row_of[s.id] == row_of[node.id]
            for s in kids[node.parent_id]  # type: ignore[index]  # narrowed above
        )

    grid = _Grid()
    col_of: dict[int, int] = {}
    stem_of: dict[
        int, int
    ] = {}  # column of the stem each branch hangs off (parent's column)

    def place(node: Node, tx: int) -> None:
        row = row_of[node.id]
        children = kids[node.id]
        top = min((row_of[k.id] for k in children), default=row)
        width = label_columns(_label(node), owned=node.owned)
        enters_below = from_below(node)

        def own_free(c: int) -> bool:
            return all(grid.at(row, c + i) is None for i in range(width + 1))

        def stem_free(c: int) -> bool:
            return all(grid.at(r, c) not in (_SQUARE, _STEM) for r in range(top, row))

        def edge_free(c: int) -> bool:
            return enters_below or all(
                grid.at(row, i) not in (_SQUARE, _LABEL) for i in range(tx + 1, c)
            )

        def corners_free(c: int) -> bool:
            # The stem turns into each child: that corner must not sit on another branch's
            # square or label. A child entered from the left also needs room right next to
            # the stem, or an earlier branch on its row would force its edge over a label.
            return all(
                grid.at(row_of[k.id], c) not in (_SQUARE, _LABEL)
                and (
                    from_below(k)
                    or all(
                        grid.at(row_of[k.id], c + 1 + i) is None
                        for i in range(label_columns(_label(k), owned=k.owned) + 1)
                    )
                )
                for k in children
            )

        # Beyond everything placed so far every cell is empty, so the search is bounded;
        # if the incoming edge cannot avoid a label within that bound, accept a crossing.
        limit = grid.width() + width + 2
        col = next(
            (
                c
                for c in range(tx + 1, limit)
                if own_free(c) and stem_free(c) and edge_free(c) and corners_free(c)
            ),
            None,
        )
        if col is None:
            col = next(
                c
                for c in range(tx + 1, limit + 1)
                if own_free(c) and stem_free(c) and corners_free(c)
            )

        for i in range(tx + 1, col):
            marker = grid.at(row, i)
            if marker is None:
                grid.cells[row, i] = _EDGE
            elif marker in (_STEM, _LABEL, _SQUARE):
                grid.crossings += 1
        grid.cells[row, col] = _SQUARE
        for i in range(1, width + 1):
            grid.cells[row, col + i] = _LABEL
        col_of[node.id] = col
        stem_of[node.id] = tx
        for r in range(row - 1, top - 1, -1):
            if grid.at(r, col) is None:
                grid.cells[r, col] = _STEM
            else:
                grid.crossings += 1
        for child in children:
            place(child, col)

    for root in roots:
        place(root, -1)

    branches = tuple(
        PlacedBranch(
            id=node.id,
            parent_id=node.parent_id,
            row=row_of[node.id],
            col=col_of[node.id],
            x=_x(col_of[node.id]),
            y=_y(row_of[node.id]),
            title=node.title,
            label=_label(node),
            status=node.status,
            is_root=node.parent_id is None,
            awaiting=node.awaiting,
            estimate=node.estimate,
            owned=node.owned,
            mark=node.mark,
        )
        for node in nodes
    )
    placed = {branch.id: branch for branch in branches}
    edges: list[Edge] = []
    for node in nodes:
        if kids[node.id]:
            edges.extend(_edges(placed[node.id], [placed[k.id] for k in kids[node.id]]))

    def label_end(branch: PlacedBranch) -> float:
        size = ROOT_NODE if branch.is_root else NODE
        return branch.x + size / 2 + 5 + _label_width(branch.label, owned=branch.owned)

    width_px = max(label_end(branch) for branch in branches) + PAD
    height_px = PAD * 2 + len(rows) * ROW
    return Tree(branches, tuple(edges), width_px, height_px, grid.crossings)


def _edges(parent: PlacedBranch, children: list[PlacedBranch]) -> list[Edge]:
    """Stem out of the parent's top edge; each child entered from its left edge, the stem
    turning right at the child's row."""
    tx = parent.x
    parent_size = ROOT_NODE if parent.is_root else NODE
    stem_top = min(child.y + RADIUS for child in children)
    edges = [Edge(None, f"M{_n(tx)} {_n(parent.y - parent_size / 2)} V{_n(stem_top)}")]
    for child in children:
        y = child.y
        edges.append(
            Edge(
                child.id,
                f"M{_n(tx)} {_n(y + RADIUS)} Q{_n(tx)} {_n(y)} {_n(tx + RADIUS)} {_n(y)}"
                f" H{_n(child.x - NODE / 2)}",
            )
        )
    return edges
