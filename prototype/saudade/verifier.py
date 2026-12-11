"""Deterministic spatial, playability, and emotional-safety verifier.

Mirrors the invariant checks from `KathiraveluLab/memories`:
- AABB building & boundary collision clearance (`PLAYER_RADIUS = 13`)
- Overworld BFS reachability from `playerSpawn` to every venue `spawnOutside`
- Interior anti-trap BFS verifying `entryMat -> counter -> keepsakeSpot -> entryMat`
- Content safety validation on all text embedded in the world specification
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from .guardrails import check_memory_safety
from .schema import (
    INTERIOR_HEIGHT,
    INTERIOR_WIDTH,
    DOOR_SPAWN_OFFSET,
    ValidationIssue,
    validate_world_structure,
)

PLAYER_RADIUS = 13
MIN_BUILDING_GAP = 40
OVERWORLD_CELL = 20
DOOR_EDGE_TOLERANCE = 2
MAX_DOOR_SPAWN_DISTANCE = DOOR_SPAWN_OFFSET * 2
INTERIOR_CELL = 20


@dataclass(frozen=True)
class VerificationReport:
    """Result of running full schema, safety, spatial, and reachability checks."""

    passed: bool
    issues: List[ValidationIssue]
    reachable_venues: List[str]

    def errors(self) -> List[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "passed": self.passed,
            "errorCount": len(self.errors()),
            "reachableVenues": self.reachable_venues,
            "issues": [i.to_dict() for i in self.issues],
        }


def circle_intersects_rect(
    cx: float,
    cy: float,
    radius: float,
    rx: float,
    ry: float,
    rw: float,
    rh: float,
) -> bool:
    """Exact circle-vs-AABB intersection check matching `memories/src/engine/constants.js`."""
    nearest_x = max(rx, min(cx, rx + rw))
    nearest_y = max(ry, min(cy, ry + rh))
    dx = cx - nearest_x
    dy = cy - nearest_y
    return (dx * dx + dy * dy) < (radius * radius)


def rects_overlap_with_margin(a: Dict[str, Any], b: Dict[str, Any], margin: float = 0.0) -> bool:
    return not (
        a["x"] + a["w"] + margin <= b["x"]
        or b["x"] + b["w"] + margin <= a["x"]
        or a["y"] + a["h"] + margin <= b["y"]
        or b["y"] + b["h"] + margin <= a["y"]
    )


def _is_overworld_pos_valid(
    x: float,
    y: float,
    width: float,
    height: float,
    venues: List[Dict[str, Any]],
    radius: float = PLAYER_RADIUS,
) -> bool:
    if x < radius or x > width - radius or y < radius or y > height - radius:
        return False
    for v in venues:
        if circle_intersects_rect(x, y, radius, v["x"], v["y"], v["w"], v["h"]):
            return False
    return True


def _bfs_reachable(
    start: Tuple[float, float],
    targets: List[Tuple[str, float, float]],
    width: float,
    height: float,
    cell: int,
    is_valid_fn,
) -> Tuple[set, Dict[str, bool]]:
    """Run 4-directional grid BFS and check whether each target cell can be reached."""
    cols = max(1, int(width // cell))
    rows = max(1, int(height // cell))

    def to_cell(px: float, py: float) -> Tuple[int, int]:
        c = max(0, min(cols - 1, int(px // cell)))
        r = max(0, min(rows - 1, int(py // cell)))
        return c, r

    def cell_center(c: int, r: int) -> Tuple[float, float]:
        return c * cell + cell / 2.0, r * cell + cell / 2.0

    sc, sr = to_cell(start[0], start[1])
    if not is_valid_fn(*cell_center(sc, sr)) and not is_valid_fn(start[0], start[1]):
        return set(), {name: False for name, _, _ in targets}

    visited = {(sc, sr)}
    queue = deque([(sc, sr)])
    while queue:
        c, r = queue.popleft()
        for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nc, nr = c + dc, r + dr
            if 0 <= nc < cols and 0 <= nr < rows and (nc, nr) not in visited:
                cx, cy = cell_center(nc, nr)
                if is_valid_fn(cx, cy):
                    visited.add((nc, nr))
                    queue.append((nc, nr))

    results: Dict[str, bool] = {}
    for name, tx, ty in targets:
        tc, tr = to_cell(tx, ty)
        reached = (tc, tr) in visited
        if not reached and is_valid_fn(tx, ty):
            # Check immediate neighbor cells when target lies on a cell boundary.
            for dc, dr in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if (tc + dc, tr + dr) in visited:
                    reached = True
                    break
        results[name] = reached
    return visited, results


def _door_alignment_problem(venue: Dict[str, Any]) -> Optional[str]:
    """Return why the door/spawnOutside are detached from the venue, or None if aligned."""
    x, y, w, h = venue["x"], venue["y"], venue["w"], venue["h"]
    dx, dy = venue["doorX"], venue["doorY"]
    so = venue["spawnOutside"]
    tol = DOOR_EDGE_TOLERANCE
    side = venue["doorSide"]

    on_edge = {
        "north": abs(dy - y) <= tol and x <= dx <= x + w,
        "south": abs(dy - (y + h)) <= tol and x <= dx <= x + w,
        "west": abs(dx - x) <= tol and y <= dy <= y + h,
        "east": abs(dx - (x + w)) <= tol and y <= dy <= y + h,
    }[side]
    if not on_edge:
        return f"door ({dx},{dy}) is not on the {side} wall of the venue"

    outside = {
        "north": so["y"] < y,
        "south": so["y"] > y + h,
        "west": so["x"] < x,
        "east": so["x"] > x + w,
    }[side]
    dist_sq = (so["x"] - dx) ** 2 + (so["y"] - dy) ** 2
    if not outside or dist_sq > MAX_DOOR_SPAWN_DISTANCE ** 2:
        return f"spawnOutside ({so['x']},{so['y']}) is not just outside the {side} door"
    return None


def _verify_venue_interior(venue: Dict[str, Any]) -> List[ValidationIssue]:
    issues: List[ValidationIssue] = []
    vid = venue["id"]
    interior = venue.get("interior") or {}
    entry = interior.get("entryMat") or {"x": INTERIOR_WIDTH // 2, "y": INTERIOR_HEIGHT - 55}
    counter = interior.get("counter") or {"x": INTERIOR_WIDTH // 2, "y": 170, "w": 180, "h": 44}
    keepsake = interior.get("keepsakeSpot") or {"x": 160, "y": 230, "w": 70, "h": 54}
    obstacles = interior.get("obstacles") or []

    # Treat furniture obstacles and counter body as solid, while target interaction points sit just outside them.
    solid_rects = [
        {"x": obs["x"], "y": obs["y"], "w": obs["w"], "h": obs["h"]}
        for obs in obstacles
        if isinstance(obs, dict) and all(k in obs for k in ("x", "y", "w", "h"))
    ]
    solid_rects.append({"x": counter["x"], "y": counter["y"], "w": counter["w"], "h": counter["h"]})

    def interior_valid(px: float, py: float) -> bool:
        if px < PLAYER_RADIUS + 16 or px > INTERIOR_WIDTH - PLAYER_RADIUS - 16:
            return False
        if py < PLAYER_RADIUS + 16 or py > INTERIOR_HEIGHT - PLAYER_RADIUS - 16:
            return False
        for rect in solid_rects:
            if circle_intersects_rect(px, py, PLAYER_RADIUS, rect["x"], rect["y"], rect["w"], rect["h"]):
                return False
        return True

    counter_stand = (counter["x"] + counter["w"] / 2.0, counter["y"] + counter["h"] + 26.0)
    keepsake_stand = (keepsake["x"] + keepsake["w"] / 2.0, keepsake["y"] + keepsake["h"] + 24.0)

    if not interior_valid(entry["x"], entry["y"]):
        issues.append(
            ValidationIssue(
                severity="error",
                code="INTERIOR_ENTRY_BLOCKED",
                category="interior",
                message=f"Interior entry mat blocked in venue '{vid}'.",
                location=f"venues[{vid}].interior.entryMat",
            )
        )
        return issues

    _, reach = _bfs_reachable(
        (entry["x"], entry["y"]),
        [("counter", counter_stand[0], counter_stand[1]), ("keepsake", keepsake_stand[0], keepsake_stand[1])],
        INTERIOR_WIDTH,
        INTERIOR_HEIGHT,
        INTERIOR_CELL,
        interior_valid,
    )
    if not reach.get("counter") or not reach.get("keepsake"):
        issues.append(
            ValidationIssue(
                severity="error",
                code="INTERIOR_TRAP",
                category="interior",
                message=f"Interior counter or keepsake unreachable from entry mat in '{vid}'.",
                location=f"venues[{vid}].interior",
                details={"reachability": reach},
            )
        )
    return issues


def _collect_world_text(spec: Dict[str, Any]) -> List[str]:
    """Gather every human-authored string that ends up in the exported game.

    HITL edits can change any of these, so all of them must pass the safety guardrail,
    not only the fields produced by elicitation.
    """
    texts: List[str] = [spec["title"], spec["sourceSummary"]]
    for v in spec["venues"]:
        memory = v["memory"]
        texts.extend([v["name"], v["proprietor"], v["greeting"], memory["title"], memory["caption"], memory["keepsake"]])
    for cue in spec.get("imageCues") or []:
        if not isinstance(cue, dict):
            continue
        texts.extend(str(cue.get(k) or "") for k in ("caption", "locationHint"))
        tags = cue.get("tags") or []
        if isinstance(tags, list):
            texts.extend(str(t) for t in tags)
    return [t for t in texts if t]


def verify_world_spec(spec: Dict[str, Any]) -> VerificationReport:
    """Run full schema, safety, bounds, collision, and BFS playability verification."""
    issues = validate_world_structure(spec)
    if any(i.severity == "error" for i in issues):
        return VerificationReport(passed=False, issues=issues, reachable_venues=[])

    # 1. Emotional safety checks across all embedded world text
    safety = check_memory_safety(" ".join(_collect_world_text(spec)))
    if not safety.allowed:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SAFETY_VIOLATION",
                category="safety",
                message=safety.reason,
                location="world.text",
                details={"flagged_terms": safety.flagged_terms},
            )
        )

    width = float(spec["bounds"]["width"])
    height = float(spec["bounds"]["height"])
    venues = spec["venues"]

    # 2. World bounds & minimum sidewalk margin between buildings
    for idx, v in enumerate(venues):
        vid = v["id"]
        if v["x"] < 30 or v["y"] < 30 or v["x"] + v["w"] > width - 30 or v["y"] + v["h"] > height - 30:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="OUT_OF_BOUNDS",
                    category="spatial",
                    message=f"Venue '{vid}' violates 30px outer walkable perimeter.",
                    location=f"venues[{idx}]",
                    details={"venue_id": vid},
                )
            )
        for jdx in range(idx + 1, len(venues)):
            other = venues[jdx]
            if rects_overlap_with_margin(v, other, margin=MIN_BUILDING_GAP):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="VENUE_OVERLAP",
                        category="spatial",
                        message=f"Venues '{vid}' and '{other['id']}' overlap or leave <{MIN_BUILDING_GAP}px sidewalk gap.",
                        location=f"venues[{idx}]",
                        details={"venue_a": vid, "venue_b": other["id"]},
                    )
                )

    # 3. Player spawn & doorway outside-spawn validity
    spawn = spec["playerSpawn"]
    if not _is_overworld_pos_valid(spawn["x"], spawn["y"], width, height, venues):
        issues.append(
            ValidationIssue(
                severity="error",
                code="SPAWN_BLOCKED",
                category="spatial",
                message="playerSpawn is out of bounds or collides with a venue.",
                location="playerSpawn",
            )
        )

    targets: List[Tuple[str, float, float]] = []
    for idx, v in enumerate(venues):
        vid = v["id"]
        so = v["spawnOutside"]
        misalignment = _door_alignment_problem(v)
        if misalignment:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DOOR_MISALIGNED",
                    category="spatial",
                    message=f"Venue '{vid}': {misalignment}.",
                    location=f"venues[{idx}]",
                    details={"venue_id": vid},
                )
            )
        if not _is_overworld_pos_valid(so["x"], so["y"], width, height, venues):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DOOR_BLOCKED",
                    category="spatial",
                    message=f"Venue '{vid}' spawnOutside collides with a building or perimeter.",
                    location=f"venues[{idx}].spawnOutside",
                    details={"venue_id": vid},
                )
            )
        else:
            targets.append((vid, float(so["x"]), float(so["y"])))

    # 4. Overworld BFS reachability from playerSpawn to all venue doorways
    _, reach_map = _bfs_reachable(
        (float(spawn["x"]), float(spawn["y"])),
        targets,
        width,
        height,
        OVERWORLD_CELL,
        lambda px, py: _is_overworld_pos_valid(px, py, width, height, venues),
    )
    reachable_venues: List[str] = []
    for v in venues:
        vid = v["id"]
        if reach_map.get(vid):
            reachable_venues.append(vid)
        else:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="DOOR_UNREACHABLE",
                    category="playability",
                    message=f"Player cannot walk from playerSpawn to venue '{vid}' doorway.",
                    location=f"venues[{vid}].spawnOutside",
                    details={"venue_id": vid},
                )
            )

    # 5. Interior anti-trap BFS checks
    for v in venues:
        issues.extend(_verify_venue_interior(v))

    passed = not any(i.severity == "error" for i in issues)
    return VerificationReport(passed=passed, issues=issues, reachable_venues=reachable_venues)
