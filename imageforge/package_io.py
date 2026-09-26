"""Package validation — the gate before any generation.

Order: schema validation, then reference validation, then scene ordering.
Blockers stop the run; the caller decides how to surface them."""

import json
from pathlib import Path

from .errors import Issue, BLOCKER
from .validator import validate, load_schema

PACKAGE_RELPATH = Path("reports") / "package.json"


def load_package(project_dir):
    """Read and fully validate the Story Forge package.
    Returns (package | None, issues)."""
    path = Path(project_dir) / PACKAGE_RELPATH
    if not path.exists():
        return None, [Issue("package-missing", BLOCKER, f"{PACKAGE_RELPATH} not found")]
    try:
        with open(path) as f:
            package = json.load(f)
    except json.JSONDecodeError as e:
        return None, [Issue("package-unparseable", BLOCKER, f"not valid JSON: {e}")]

    issues = [Issue("schema", BLOCKER, e)
              for e in validate(package, load_schema("package.schema.json"))]
    if issues:
        return package, issues

    scenes = package["scenes"]
    scene_ids = {s["scene_id"] for s in scenes}

    # scene ordering: contiguous 1..N, ids consistent, count consistent
    for i, scene in enumerate(scenes, start=1):
        if scene["scene_number"] != i:
            issues.append(Issue("scene-order", BLOCKER,
                                f"position {i} holds scene_number {scene['scene_number']}"))
        if scene["scene_id"] != f"scene-{i:03d}":
            issues.append(Issue("scene-id", BLOCKER,
                                f"scene_number {i} has scene_id {scene['scene_id']}",
                                scene_id=scene["scene_id"]))
    if package["scene_count"] != len(scenes):
        issues.append(Issue("scene-count", BLOCKER,
                            f"scene_count {package['scene_count']} != {len(scenes)} scenes"))

    # reference validation
    for scene in scenes:
        sid = scene["scene_id"]
        if not (scene["character_references"] or scene.get("animal_references")
                or scene["object_references"]):
            issues.append(Issue("no-references", BLOCKER,
                                "scene has no character/animal/object references", sid))
        if not scene.get("location_reference"):
            issues.append(Issue("no-location", BLOCKER, "empty location_reference", sid))
        for n in scene["regeneration_rules"]["neighbours"]:
            if n not in scene_ids:
                issues.append(Issue("bad-neighbour", BLOCKER,
                                    f"regeneration neighbour {n} is not a scene", sid))
    return package, issues


def visual_bible_version(package):
    import hashlib
    blob = json.dumps(package["visual_bible"], sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def prompt_version(scene):
    import hashlib
    return hashlib.sha256(scene["image_prompt"].encode()).hexdigest()[:12]
