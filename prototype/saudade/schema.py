"""Declarative `saudade.world.v1` schema definitions and structural validation.

Aligned with `KathiraveluLab/memories` (data/engine separation) and
`KathiraveluLab/DREAMS/data_integrity` issue-reporting conventions.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal

SCHEMA_VERSION = "saudade.world.v1"
VALID_MODES = ("real_city", "personal_place", "imaginary_world")
VALID_DOOR_SIDES = ("north", "south", "east", "west")
VALID_MOODS = ("morning", "afternoon", "golden_hour", "lantern_evening")

DEFAULT_WORLD_WIDTH = 1200
DEFAULT_WORLD_HEIGHT = 800
INTERIOR_WIDTH = 760
INTERIOR_HEIGHT = 460
DOOR_SPAWN_OFFSET = 32


@dataclass(frozen=True)
class ValidationIssue:
    """Structured diagnostic emitted by schema, spatial, or safety checks."""

    severity: Literal["error", "warning", "info"]
    code: str
    category: str
    message: str
    location: str
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "severity": self.severity,
            "code": self.code,
            "category": self.category,
            "message": self.message,
            "location": self.location,
            "details": self.details,
        }


def validate_world_structure(spec: Any) -> List[ValidationIssue]:
    """Validate structural types and required keys for `saudade.world.v1`."""
    issues: List[ValidationIssue] = []

    if not isinstance(spec, dict):
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_INVALID_ROOT",
                category="schema",
                message="World specification must be a JSON object.",
                location="root",
            )
        )
        return issues

    if spec.get("schemaVersion") != SCHEMA_VERSION:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_VERSION_MISMATCH",
                category="schema",
                message=f"schemaVersion must equal '{SCHEMA_VERSION}'.",
                location="schemaVersion",
                details={"actual": spec.get("schemaVersion")},
            )
        )

    for key in ("id", "title", "mode", "sourceSummary"):
        val = spec.get(key)
        if not isinstance(val, str) or not val.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_MISSING_FIELD",
                    category="schema",
                    message=f"Missing or empty string field '{key}'.",
                    location=key,
                )
            )

    if spec.get("mode") not in VALID_MODES:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_INVALID_MODE",
                category="schema",
                message=f"mode must be one of {VALID_MODES}.",
                location="mode",
                details={"actual": spec.get("mode")},
            )
        )

    mood = spec.get("mood", "golden_hour")
    if mood not in VALID_MOODS:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_INVALID_MOOD",
                category="schema",
                message=f"mood must be one of {VALID_MOODS}.",
                location="mood",
                details={"actual": mood},
            )
        )

    bounds = spec.get("bounds")
    if not isinstance(bounds, dict) or not all(
        isinstance(bounds.get(k), (int, float)) and bounds.get(k) > 0 for k in ("width", "height")
    ):
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_INVALID_BOUNDS",
                category="schema",
                message="bounds must define positive numeric 'width' and 'height'.",
                location="bounds",
            )
        )

    spawn = spec.get("playerSpawn")
    if not _is_point(spawn):
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_INVALID_SPAWN",
                category="schema",
                message="playerSpawn must define numeric 'x' and 'y'.",
                location="playerSpawn",
            )
        )

    venues = spec.get("venues")
    if not isinstance(venues, list) or len(venues) == 0:
        issues.append(
            ValidationIssue(
                severity="error",
                code="SCHEMA_EMPTY_VENUES",
                category="schema",
                message="venues must be a non-empty list.",
                location="venues",
            )
        )
        return issues

    seen_ids = set()
    for idx, venue in enumerate(venues):
        loc = f"venues[{idx}]"
        if not isinstance(venue, dict):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_INVALID_VENUE",
                    category="schema",
                    message="Each venue must be an object.",
                    location=loc,
                )
            )
            continue

        vid = venue.get("id")
        if not isinstance(vid, str) or not vid.strip():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_MISSING_FIELD",
                    category="schema",
                    message="Venue id must be a non-empty string.",
                    location=f"{loc}.id",
                )
            )
        elif vid in seen_ids:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_DUPLICATE_ID",
                    category="schema",
                    message=f"Duplicate venue id '{vid}'.",
                    location=f"{loc}.id",
                )
            )
        else:
            seen_ids.add(vid)

        for str_key in ("name", "proprietor", "greeting"):
            val = venue.get(str_key)
            if not isinstance(val, str) or not val.strip():
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="SCHEMA_MISSING_FIELD",
                        category="schema",
                        message=f"Venue missing non-empty '{str_key}'.",
                        location=f"{loc}.{str_key}",
                    )
                )

        for num_key in ("x", "y", "w", "h", "doorX", "doorY"):
            val = venue.get(num_key)
            if not isinstance(val, (int, float)):
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="SCHEMA_INVALID_GEOMETRY",
                        category="schema",
                        message=f"Venue '{num_key}' must be numeric.",
                        location=f"{loc}.{num_key}",
                    )
                )
        if isinstance(venue.get("w"), (int, float)) and venue["w"] < 80:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_VENUE_TOO_SMALL",
                    category="schema",
                    message="Venue width 'w' must be >= 80.",
                    location=f"{loc}.w",
                )
            )
        if isinstance(venue.get("h"), (int, float)) and venue["h"] < 70:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_VENUE_TOO_SMALL",
                    category="schema",
                    message="Venue height 'h' must be >= 70.",
                    location=f"{loc}.h",
                )
            )

        if venue.get("doorSide") not in VALID_DOOR_SIDES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_INVALID_DOOR_SIDE",
                    category="schema",
                    message=f"doorSide must be one of {VALID_DOOR_SIDES}.",
                    location=f"{loc}.doorSide",
                )
            )

        if not _is_point(venue.get("spawnOutside")):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_INVALID_SPAWN_OUTSIDE",
                    category="schema",
                    message="spawnOutside must define numeric 'x' and 'y'.",
                    location=f"{loc}.spawnOutside",
                )
            )

        memory = venue.get("memory")
        if not isinstance(memory, dict) or not all(
            isinstance(memory.get(k), str) and memory.get(k).strip()
            for k in ("id", "title", "caption", "keepsake")
        ):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="SCHEMA_INVALID_MEMORY",
                    category="schema",
                    message="Venue memory must include non-empty id, title, caption, and keepsake.",
                    location=f"{loc}.memory",
                )
            )

        issues.extend(_validate_interior(venue.get("interior"), f"{loc}.interior"))

    return issues


def sync_door_geometry(venue: Dict[str, Any]) -> None:
    """Recompute doorX, doorY and spawnOutside from the venue AABB and doorSide (in place)."""
    side = venue.get("doorSide", "south")
    x, y, w, h = venue["x"], venue["y"], venue["w"], venue["h"]
    if side == "north":
        venue["doorX"] = x + w // 2
        venue["doorY"] = y
        venue["spawnOutside"] = {"x": venue["doorX"], "y": y - DOOR_SPAWN_OFFSET}
    elif side == "east":
        venue["doorX"] = x + w
        venue["doorY"] = y + h // 2
        venue["spawnOutside"] = {"x": x + w + DOOR_SPAWN_OFFSET, "y": venue["doorY"]}
    elif side == "west":
        venue["doorX"] = x
        venue["doorY"] = y + h // 2
        venue["spawnOutside"] = {"x": x - DOOR_SPAWN_OFFSET, "y": venue["doorY"]}
    else:
        venue["doorSide"] = "south"
        venue["doorX"] = x + w // 2
        venue["doorY"] = y + h
        venue["spawnOutside"] = {"x": venue["doorX"], "y": y + h + DOOR_SPAWN_OFFSET}


def _validate_interior(interior: Any, loc: str) -> List[ValidationIssue]:
    """Validate optional interior layout geometry so the verifier never sees malformed rects."""
    if interior is None:
        return []

    def issue(where: str, message: str) -> ValidationIssue:
        return ValidationIssue(
            severity="error",
            code="SCHEMA_INVALID_INTERIOR",
            category="schema",
            message=message,
            location=where,
        )

    if not isinstance(interior, dict):
        return [issue(loc, "interior must be an object.")]

    issues: List[ValidationIssue] = []
    for rect_key in ("counter", "keepsakeSpot"):
        if rect_key in interior and not _is_rect(interior[rect_key]):
            issues.append(issue(f"{loc}.{rect_key}", f"interior.{rect_key} must define numeric 'x', 'y', 'w', 'h'."))
    if "entryMat" in interior and not _is_point(interior["entryMat"]):
        issues.append(issue(f"{loc}.entryMat", "interior.entryMat must define numeric 'x' and 'y'."))

    obstacles = interior.get("obstacles", [])
    if not isinstance(obstacles, list):
        issues.append(issue(f"{loc}.obstacles", "interior.obstacles must be a list."))
    else:
        for idx, obs in enumerate(obstacles):
            if not _is_rect(obs):
                issues.append(
                    issue(f"{loc}.obstacles[{idx}]", "Each interior obstacle must define numeric 'x', 'y', 'w', 'h'.")
                )
    return issues


def _is_rect(obj: Any) -> bool:
    return _is_point(obj) and all(isinstance(obj.get(k), (int, float)) and obj.get(k) > 0 for k in ("w", "h"))


def _is_point(obj: Any) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("x"), (int, float))
        and isinstance(obj.get("y"), (int, float))
    )
