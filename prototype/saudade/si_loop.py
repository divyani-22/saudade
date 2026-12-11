"""Bounded Super Intelligence (SI) Loop Engineering: Generate -> Verify -> Repair.

Takes an initial or HITL-modified `saudade.world.v1` specification, runs the
deterministic verifier, diagnoses spatial/playability defects, applies targeted
repairs up to `max_iterations`, and records an auditable trace of every cycle.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List

from .verifier import (
    INTERIOR_HEIGHT,
    INTERIOR_WIDTH,
    MIN_BUILDING_GAP,
    PLAYER_RADIUS,
    VerificationReport,
    circle_intersects_rect,
    rects_overlap_with_margin,
    verify_world_spec,
)


@dataclass(frozen=True)
class LoopIterationRecord:
    """Single iteration telemetry in the SI verify-repair control loop."""

    iteration: int
    passed: bool
    issue_codes: List[str]
    actions_taken: List[str]


@dataclass(frozen=True)
class SILoopResult:
    """Outcome of the bounded SI Loop verification and repair pass."""

    converged: bool
    iterations_used: int
    spec: Dict[str, Any]
    final_report: VerificationReport
    trace: List[LoopIterationRecord] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "converged": self.converged,
            "iterationsUsed": self.iterations_used,
            "finalReport": self.final_report.to_dict(),
            "trace": [
                {
                    "iteration": t.iteration,
                    "passed": t.passed,
                    "issueCodes": t.issue_codes,
                    "actionsTaken": t.actions_taken,
                }
                for t in self.trace
            ],
        }


def _recompute_door_geometry(venue: Dict[str, Any]) -> None:
    """Keep doorX, doorY, and spawnOutside synchronized with venue AABB."""
    side = venue.get("doorSide", "south")
    x, y, w, h = venue["x"], venue["y"], venue["w"], venue["h"]
    if side == "north":
        venue["doorX"] = x + w // 2
        venue["doorY"] = y
        venue["spawnOutside"] = {"x": venue["doorX"], "y": y - 32}
    elif side == "east":
        venue["doorX"] = x + w
        venue["doorY"] = y + h // 2
        venue["spawnOutside"] = {"x": x + w + 32, "y": venue["doorY"]}
    elif side == "west":
        venue["doorX"] = x
        venue["doorY"] = y + h // 2
        venue["spawnOutside"] = {"x": x - 32, "y": venue["doorY"]}
    else:
        venue["doorSide"] = "south"
        venue["doorX"] = x + w // 2
        venue["doorY"] = y + h
        venue["spawnOutside"] = {"x": venue["doorX"], "y": y + h + 32}


def _find_free_slot(
    venue: Dict[str, Any],
    placed: List[Dict[str, Any]],
    width: float,
    height: float,
) -> tuple[int, int]:
    """Scan deterministic candidate promenade slots until one has clear bounds & gap."""
    w, h = int(venue["w"]), int(venue["h"])
    for cy in range(70, int(height - h - 90), 80):
        for cx in range(60, int(width - w - 60), 80):
            candidate = {"x": cx, "y": cy, "w": w, "h": h}
            if all(not rects_overlap_with_margin(candidate, p, margin=MIN_BUILDING_GAP + 10) for p in placed):
                return cx, cy
    return 60, 70


def _repair_once(spec: Dict[str, Any], report: VerificationReport) -> List[str]:
    """Apply deterministic targeted fixes based on verifier diagnostics."""
    actions: List[str] = []
    width = float(spec["bounds"]["width"])
    height = float(spec["bounds"]["height"])
    venues = spec["venues"]
    by_id = {v["id"]: v for v in venues}
    codes = {issue.code for issue in report.errors()}

    if "OUT_OF_BOUNDS" in codes:
        for v in venues:
            clamped_x = max(48, min(int(width - v["w"] - 48), int(v["x"])))
            clamped_y = max(48, min(int(height - v["h"] - 96), int(v["y"])))
            if clamped_x != v["x"] or clamped_y != v["y"]:
                v["x"], v["y"] = clamped_x, clamped_y
                _recompute_door_geometry(v)
                actions.append(f"clamped_bounds:{v['id']}")

    if "VENUE_OVERLAP" in codes or "DOOR_UNREACHABLE" in codes:
        placed: List[Dict[str, Any]] = []
        for v in venues:
            conflict = any(rects_overlap_with_margin(v, p, margin=MIN_BUILDING_GAP) for p in placed)
            if conflict:
                nx, ny = _find_free_slot(v, placed, width, height)
                v["x"], v["y"] = nx, ny
                _recompute_door_geometry(v)
                actions.append(f"relocated_venue:{v['id']}->({nx},{ny})")
            placed.append(v)

    if "DOOR_BLOCKED" in codes:
        for issue in report.errors():
            if issue.code == "DOOR_BLOCKED":
                vid = issue.details.get("venue_id")
                if vid in by_id:
                    _recompute_door_geometry(by_id[vid])
                    actions.append(f"reset_door_spawn:{vid}")

    if "SPAWN_BLOCKED" in codes:
        sx, sy = spec["playerSpawn"]["x"], spec["playerSpawn"]["y"]
        def blocked(px: float, py: float) -> bool:
            if px < 40 or px > width - 40 or py < 40 or py > height - 40:
                return True
            return any(circle_intersects_rect(px, py, PLAYER_RADIUS, v["x"], v["y"], v["w"], v["h"]) for v in venues)

        if blocked(sx, sy):
            for cy in range(int(height // 2), int(height - 60), 40):
                found = False
                for cx in range(80, int(width - 80), 60):
                    if not blocked(cx, cy):
                        spec["playerSpawn"] = {"x": cx, "y": cy}
                        actions.append(f"relocated_player_spawn->({cx},{cy})")
                        found = True
                        break
                if found:
                    break

    if "INTERIOR_ENTRY_BLOCKED" in codes or "INTERIOR_TRAP" in codes:
        for issue in report.errors():
            if issue.code in ("INTERIOR_ENTRY_BLOCKED", "INTERIOR_TRAP"):
                # Extract venue id from location "venues[<id>].interior..."
                loc = issue.location
                vid = loc.split("[", 1)[1].split("]", 1)[0] if "[" in loc and "]" in loc else None
                if vid and vid in by_id:
                    by_id[vid]["interior"] = {
                        "counter": {"x": 290, "y": 140, "w": 180, "h": 44},
                        "keepsakeSpot": {"x": 150, "y": 235, "w": 70, "h": 54},
                        "entryMat": {"x": INTERIOR_WIDTH // 2, "y": INTERIOR_HEIGHT - 55},
                        "obstacles": [
                            {"id": "table-left", "x": 85, "y": 95, "w": 85, "h": 48},
                            {"id": "table-right", "x": 585, "y": 95, "w": 85, "h": 48},
                        ],
                    }
                    actions.append(f"repaired_interior_layout:{vid}")

    return actions


def run_si_loop(initial_spec: Dict[str, Any], *, max_iterations: int = 8) -> SILoopResult:
    """Execute bounded generate-verify-repair loop until verified or budget exhausted."""
    working = copy.deepcopy(initial_spec)
    trace: List[LoopIterationRecord] = []

    for step in range(1, max_iterations + 1):
        report = verify_world_spec(working)
        issue_codes = [i.code for i in report.errors()]
        if report.passed:
            trace.append(
                LoopIterationRecord(
                    iteration=step,
                    passed=True,
                    issue_codes=[],
                    actions_taken=["verified_clean"],
                )
            )
            return SILoopResult(
                converged=True,
                iterations_used=step,
                spec=working,
                final_report=report,
                trace=trace,
            )

        # Safety violations and schema errors cannot be fixed by spatial repair: stop cleanly.
        # (The repair step assumes a structurally valid spec and would crash on e.g. missing bounds.)
        if any(i.code == "SAFETY_VIOLATION" or i.category == "schema" for i in report.errors()):
            trace.append(
                LoopIterationRecord(
                    iteration=step,
                    passed=False,
                    issue_codes=issue_codes,
                    actions_taken=["halted_non_spatial_violation"],
                )
            )
            return SILoopResult(
                converged=False,
                iterations_used=step,
                spec=working,
                final_report=report,
                trace=trace,
            )

        actions = _repair_once(working, report)
        trace.append(
            LoopIterationRecord(
                iteration=step,
                passed=False,
                issue_codes=issue_codes,
                actions_taken=actions or ["no_repair_action_matched"],
            )
        )
        if not actions:
            return SILoopResult(
                converged=False,
                iterations_used=step,
                spec=working,
                final_report=report,
                trace=trace,
            )

    final_report = verify_world_spec(working)
    return SILoopResult(
        converged=final_report.passed,
        iterations_used=max_iterations,
        spec=working,
        final_report=final_report,
        trace=trace,
    )
