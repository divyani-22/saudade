"""3-Mode Happy-Place Memory Elicitation & HITL Blueprint Compiler.

Supports the three core world modes highlighted in `KathiraveluLab/saudade#4`:
1. `real_city` — named real-world cities/neighborhoods (e.g., Lisbon, Pune, Kyoto)
2. `personal_place` — unmapped personal places (grandparents' courtyard, village lane)
3. `imaginary_world` — fantastical/creative worlds (underwater mermaid kingdom, cloud library)

Accepts text memories plus optional photo/image metadata (bridging `DREAMS` inputs)
and supports intermittent Human-in-the-Loop (HITL) edits before final compilation.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .guardrails import check_memory_safety
from .schema import DEFAULT_WORLD_HEIGHT, DEFAULT_WORLD_WIDTH, SCHEMA_VERSION, sync_door_geometry

_IMAGINARY_KEYWORDS = re.compile(
    r"\b(mermaid|underwater|coral|kingdom|dragon|cloud|floating|starlight|magic|crystal|enchanted|space|moon|fairy)\b",
    re.IGNORECASE,
)
_REAL_CITY_KEYWORDS = re.compile(
    r"\b(lisbon|lisboa|pune|mumbai|tokyo|kyoto|paris|anchorage|seattle|london|city|street|tram|metro|cafe|plaza|station|avenue|market)\b",
    re.IGNORECASE,
)

_MODE_PALETTES = {
    "real_city": {
        "ground": "#e8dfd1",
        "road": "#b8b0a4",
        "accent": "#1b4d89",
        "wall": "#f3ead8",
        "roof": "#b84a32",
        "trim": "#2b6cb0",
    },
    "personal_place": {
        "ground": "#e3ead8",
        "road": "#cbb799",
        "accent": "#2f6f4e",
        "wall": "#f6edd9",
        "roof": "#9c5233",
        "trim": "#3b7a57",
    },
    "imaginary_world": {
        "ground": "#d8f0f2",
        "road": "#9ed5de",
        "accent": "#0e7490",
        "wall": "#e0f7fa",
        "roof": "#7c3aed",
        "trim": "#0891b2",
    },
}


@dataclass(frozen=True)
class ImageMemoryCue:
    """Lightweight multimodal image cue (compatible with DREAMS captions/EXIF)."""

    filename: str
    caption: str = ""
    tags: List[str] = field(default_factory=list)
    location_hint: str = ""


def detect_world_mode(text: str, explicit_mode: Optional[str] = None) -> str:
    """Infer whether memory describes a real city, personal place, or imaginary world."""
    if explicit_mode in ("real_city", "personal_place", "imaginary_world"):
        return explicit_mode
    if _IMAGINARY_KEYWORDS.search(text):
        return "imaginary_world"
    if _REAL_CITY_KEYWORDS.search(text):
        return "real_city"
    return "personal_place"


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "memory-world"


def _extract_highlights(text: str, image_cues: Sequence[ImageMemoryCue]) -> List[str]:
    """Extract candidate venue/landmark concepts from text and image cues."""
    candidates: List[str] = []
    # Split on commas / conjunctions to pull distinct remembered places or objects.
    chunks = re.split(r"[,.;]+|\band\b|\bwith\b", text)
    for raw in chunks:
        cleaned = re.sub(
            r"^\s*(i remember|my happy place is|we used to|there was|there is|walking through|a|an|the|in|at|near)\s+",
            "",
            raw.strip(),
            flags=re.IGNORECASE,
        ).strip()
        words = cleaned.split()
        if 1 <= len(words) <= 6 and len(cleaned) >= 4:
            candidates.append(cleaned.title())

    for cue in image_cues:
        if cue.caption.strip():
            candidates.append(cue.caption.strip().title()[:42])
        elif cue.location_hint.strip():
            candidates.append(cue.location_hint.strip().title()[:42])

    # Deduplicate preserving order
    unique: List[str] = []
    seen = set()
    for item in candidates:
        key = item.lower()
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique


def _default_venues_for_mode(mode: str) -> List[Dict[str, str]]:
    if mode == "imaginary_world":
        return [
            {
                "name": "Coral Lantern Grotto",
                "proprietor": "Nerissa",
                "greeting": "Welcome beneath the glowing tide! Follow the pearl shells whenever you want to rest.",
                "keepsake": "Glowing Sea Glass Charm",
                "caption": "Soft turquoise ripples and singing shells illuminating the grotto.",
            },
            {
                "name": "Kelp & Starlight Conservatory",
                "proprietor": "Caspian",
                "greeting": "Every melody here grows like sea-blossoms—take a starlight reed with you.",
                "keepsake": "Starlight Flute Shell",
                "caption": "Gentle harp notes drifting through bioluminescent arches.",
            },
            {
                "name": "Pearl Story Pavilion",
                "proprietor": "Marina",
                "greeting": "Place your favorite memory inside this pearl dome so friends can visit it too.",
                "keepsake": "Tidepool Memory Pearl",
                "caption": "Quiet shimmer of shared stories floating above smooth sand.",
            },
        ]
    if mode == "real_city":
        return [
            {
                "name": "Corner Bakery & Espresso",
                "proprietor": "Ines",
                "greeting": "Bom dia! Warm pastries just came out of the brick oven.",
                "keepsake": "Warm Sugar Pastry Ticket",
                "caption": "Morning sunlight across tiled facades and sweet cinnamon steam.",
            },
            {
                "name": "Hilltop Bookshop",
                "proprietor": "Mateus",
                "greeting": "Take your time browsing the wooden shelves—every postcard holds a street song.",
                "keepsake": "Illustrated Street Postcard",
                "caption": "Quiet pages, tram bells outside, and friendly conversation.",
            },
            {
                "name": "Miradouro Tea Kiosk",
                "proprietor": "Clara",
                "greeting": "Look out over the rooftops and catch your breath before wandering on.",
                "keepsake": "Brass Viewpoint Compass",
                "caption": "Breeze over terracotta roofs as golden hour settles in.",
            },
        ]
    return [
        {
            "name": "Grandmother's Kitchen Porch",
            "proprietor": "Aai",
            "greeting": "Come sit in the shade—the kettle is warm and mangoes are ripening outside.",
            "keepsake": "Brass Spice Tin",
            "caption": "Warm cardamom aroma and quiet afternoon laughter on the porch.",
        },
        {
            "name": "Courtyard Banyan & Swing",
            "proprietor": "Dada",
            "greeting": "Remember how the evening breeze rustled the leaves right above this bench?",
            "keepsake": "Pressed Banyan Leaf",
            "caption": "Dappled sunlight through wide green leaves and gentle wind.",
        },
        {
            "name": "Lantern Veranda",
            "proprietor": "Meera",
            "greeting": "We hung paper lanterns for every story worth keeping.",
            "keepsake": "Paper Firefly Lantern",
            "caption": "Soft amber glow across stone steps at dusk.",
        },
    ]


def elicit_world_from_memory(
    memory_text: str,
    *,
    title: Optional[str] = None,
    mode: Optional[str] = None,
    mood: str = "golden_hour",
    image_cues: Sequence[ImageMemoryCue] = (),
) -> Dict[str, Any]:
    """Compile a safe memory description (+ optional image cues) into `saudade.world.v1`.

    Raises ValueError if the safety guardrail blocks the input.
    """
    safety = check_memory_safety(
        memory_text,
        [f"{c.caption} {' '.join(c.tags)} {c.location_hint}" for c in image_cues],
    )
    if not safety.allowed:
        raise ValueError(f"Memory guardrail blocked input ({safety.category}): {safety.reason} {safety.suggestion}")

    resolved_mode = detect_world_mode(memory_text, explicit_mode=mode)
    palette = _MODE_PALETTES[resolved_mode]
    highlights = _extract_highlights(memory_text, image_cues)
    defaults = _default_venues_for_mode(resolved_mode)

    world_title = (title or "").strip() or (
        highlights[0] if highlights else f"My {resolved_mode.replace('_', ' ').title()}"
    )
    world_id = _slugify(world_title)

    # Place 3 venues along a clean walkable upper promenade with generous sidewalk spacing.
    slot_positions = [(140, 120), (480, 120), (820, 120)]
    venues: List[Dict[str, Any]] = []

    for idx, (vx, vy) in enumerate(slot_positions):
        template = defaults[idx % len(defaults)]
        custom_name = highlights[idx] if idx < len(highlights) and len(highlights[idx]) >= 5 else template["name"]
        venue_id = f"venue-{idx + 1}-{_slugify(custom_name)[:20]}"
        w, h = 210, 150
        door_x = vx + w // 2
        door_y = vy + h

        venues.append(
            {
                "id": venue_id,
                "name": custom_name,
                "x": vx,
                "y": vy,
                "w": w,
                "h": h,
                "doorSide": "south",
                "doorX": door_x,
                "doorY": door_y,
                "spawnOutside": {"x": door_x, "y": door_y + 32},
                "proprietor": template["proprietor"],
                "greeting": template["greeting"],
                "palette": {
                    "wall": palette["wall"],
                    "roof": palette["roof"],
                    "trim": palette["trim"],
                },
                "interior": {
                    "counter": {"x": 380, "y": 170, "w": 180, "h": 44},
                    "keepsakeSpot": {"x": 160, "y": 230, "w": 70, "h": 54},
                    "entryMat": {"x": 380, "y": 405},
                    "obstacles": [
                        {"id": "table-left", "x": 110, "y": 110, "w": 90, "h": 50},
                        {"id": "table-right", "x": 550, "y": 130, "w": 95, "h": 55},
                    ],
                },
                "memory": {
                    "id": f"mem-{idx + 1}-{world_id[:14]}",
                    "title": f"Memory at {custom_name}",
                    "caption": template["caption"],
                    "keepsake": template["keepsake"],
                },
            }
        )

    return {
        "schemaVersion": SCHEMA_VERSION,
        "id": world_id,
        "title": world_title,
        "mode": resolved_mode,
        "mood": mood if mood in ("morning", "afternoon", "golden_hour", "lantern_evening") else "golden_hour",
        "sourceSummary": memory_text.strip(),
        "imageCues": [
            {"filename": c.filename, "caption": c.caption, "tags": list(c.tags), "locationHint": c.location_hint}
            for c in image_cues
        ],
        "palette": palette,
        "bounds": {"width": DEFAULT_WORLD_WIDTH, "height": DEFAULT_WORLD_HEIGHT},
        "playerSpawn": {"x": 245, "y": 420},
        "walkwayY": 380,
        "venues": venues,
    }


def apply_hitl_edits(spec: Dict[str, Any], edits: Dict[str, Any]) -> Dict[str, Any]:
    """Apply intermittent Human-in-the-Loop (HITL) creator edits to a world spec.

    Supported edits:
      - `title`, `mood`, `mode`
      - `venues`: dict keyed by venue index (int/str) or venue `id` updating
        `name`, `proprietor`, `greeting`, `x`, `y`, or `memory.keepsake`/`caption`.
    """
    updated = copy.deepcopy(spec)
    for top_key in ("title", "mood", "mode"):
        if top_key in edits and isinstance(edits[top_key], str) and edits[top_key].strip():
            updated[top_key] = edits[top_key].strip()

    venue_edits = edits.get("venues")
    if isinstance(venue_edits, dict):
        venues = updated.get("venues", [])
        by_id = {v.get("id"): v for v in venues if isinstance(v, dict)}
        for target_key, patch in venue_edits.items():
            if not isinstance(patch, dict):
                continue
            target_venue = None
            if isinstance(target_key, int) or (isinstance(target_key, str) and target_key.isdigit()):
                idx = int(target_key)
                if 0 <= idx < len(venues):
                    target_venue = venues[idx]
            elif target_key in by_id:
                target_venue = by_id[target_key]

            if target_venue is None:
                continue

            for field_name in ("name", "proprietor", "greeting", "x", "y"):
                if field_name in patch:
                    target_venue[field_name] = patch[field_name]
            # Moving a venue must move its door and outside spawn with it, otherwise the
            # player exits the building at its old location.
            if ("x" in patch or "y" in patch) and all(
                isinstance(target_venue.get(k), (int, float)) for k in ("x", "y", "w", "h")
            ):
                sync_door_geometry(target_venue)
            if "memory" in patch and isinstance(patch["memory"], dict):
                target_venue.setdefault("memory", {}).update(patch["memory"])

    return updated
