"""Deterministic generation pipeline.

PACKAGE INPUT -> package/schema/reference/ordering validation -> generation
planning (authority check + effective prompt) -> scene-by-scene generation ->
output validation -> continuity validation -> targeted regeneration ->
images/manifest.json + reports/image-package.json (the Image Forge package).

Every image is traceable: project_id, story_id, scene_id, generation_id,
prompt_version, visual_bible_version, provider, model, seed, timestamp,
validation result, regeneration_count.
"""

import datetime
import hashlib
import json
from pathlib import Path

from . import authority
from .errors import Issue, PackageInvalid, BLOCKER, blockers
from .package_io import load_package, prompt_version, visual_bible_version
from .providers import get_provider
from .validator import validate, load_schema

IMAGES_DIR = "images"
JOBS_DIR = "images/jobs"
MANIFEST_PATH = "images/manifest.json"
IMAGE_PACKAGE_PATH = "reports/image-package.json"


def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# Generation planning
# ---------------------------------------------------------------------------

def plan_job(package, scene, attempt):
    """Build the generation job for one scene: authority check, deterministic
    prompt correction, full traceability identity."""
    issues, corrections = authority.check_scene(scene)
    visual_bible = package.get("visual_bible", {})
    effective_prompt, corrected = authority.build_effective_prompt(
        scene, corrections, visual_bible)
    pv = prompt_version(scene)
    return {
        "generation_id": f"{package['project_id']}-{scene['scene_id']}-g{attempt:02d}",
        "project_id": package["project_id"],
        "story_id": package["story_id"],
        "scene_id": scene["scene_id"],
        "scene_number": scene["scene_number"],
        "attempt": attempt,
        "prompt_version": pv,
        "visual_bible_version": visual_bible_version(package),
        "aspect_ratio": scene["aspect_ratio"],
        "effective_prompt": effective_prompt,
        "prompt_corrected": corrected,
        "negative_prompt": authority.merge_negatives(
            scene["negative_prompt"], visual_bible),
        "authority_issues": [i.to_dict() for i in issues],
        "authority_corrections": corrections,
    }, issues


# ---------------------------------------------------------------------------
# Output + continuity validation
# ---------------------------------------------------------------------------

def validate_output(image_path, meta, job):
    """Deterministic checks on a generated asset. Vision-based semantic
    continuity checks are a future provider concern; the hooks and recorded
    references make that possible without changing this contract."""
    checks = []

    def check(name, ok, detail=""):
        checks.append({"check": name, "status": "pass" if ok else "fail", "detail": detail})

    p = Path(image_path)
    check("file-exists", p.exists() and p.stat().st_size > 0)
    if p.exists():
        check("png-signature", p.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n")
    w, h = meta.get("width", 0), meta.get("height", 0)
    aw, ah = (int(x) for x in job["aspect_ratio"].split(":"))
    check("aspect-ratio", h > 0 and abs(w / h - aw / ah) < 0.02,
          f"{w}x{h} vs {job['aspect_ratio']}")
    check("metadata-complete", all(k in meta for k in ("provider", "model", "seed")))
    status = "pass" if all(c["status"] == "pass" for c in checks) else "fail"
    return {"status": status, "checks": checks}


def validate_continuity(record, manifest_images):
    """Cross-scene deterministic checks: neighbours exist and the whole set
    was produced by one provider+model (mixed providers break style)."""
    checks = []
    by_id = {r["scene_id"]: r for r in manifest_images}
    for n in record["regeneration_rules"]["neighbours"]:
        other = by_id.get(n)
        checks.append({"check": f"neighbour-{n}", "detail": "",
                       "status": "pass" if other and other["validation"]["status"] == "pass" else "fail"})
        if other and (other["provider"], other["model"]) != (record["provider"], record["model"]):
            checks.append({"check": f"provider-consistency-{n}", "status": "fail",
                           "detail": f"{record['provider']}/{record['model']} vs {other['provider']}/{other['model']}"})
    status = "pass" if all(c["status"] == "pass" for c in checks) else "fail"
    return {"status": status, "checks": checks}


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------

def generate_scene(project_dir, package, scene, provider, attempt=1):
    """Generate ONE scene independently. Returns its manifest record."""
    project_dir = Path(project_dir)
    job, _ = plan_job(package, scene, attempt)
    gaps = provider.validate_capabilities({"aspect_ratio": job["aspect_ratio"]})
    if gaps:
        raise PackageInvalid([Issue("provider-capability", BLOCKER, g, scene["scene_id"])
                              for g in gaps])
    image_rel = f"{IMAGES_DIR}/{scene['scene_id']}.png"
    out_path = project_dir / image_rel
    out_path.parent.mkdir(parents=True, exist_ok=True)
    job_file = project_dir / JOBS_DIR / f"{job['generation_id']}.json"
    prior = None
    if (attempt == 1 and out_path.exists() and out_path.stat().st_size > 0
            and job_file.exists()):
        with open(job_file) as f:
            prior = json.load(f)
        # Only resume if the SAME provider produced the existing image. A
        # resume is for an interrupted batch (e.g. a long FLUX run that hit the
        # stage timeout) — reuse those scenes so a re-run only fills the gaps.
        # But if the provider changed (mock -> comfyui, flux -> comfyui, …) the
        # on-disk image is stale: regenerate it rather than silently keeping the
        # old one. (This was the silent skip-on-existing bug.)
        if prior.get("output", {}).get("provider") != provider.name:
            prior = None
    if prior is not None:
        job = prior
        meta = job["output"]
    else:
        meta = (provider.regenerate if attempt > 1 else provider.generate)(job, out_path)
        job["generated_at"] = _now()
        job["output"] = {**meta, "file": image_rel, "sha256": _sha256_file(out_path)}
        job["validation"] = validate_output(out_path, meta, job)
        _save_json(job_file, job)
    return {
        "scene_id": scene["scene_id"],
        "scene_number": scene["scene_number"],
        "file": image_rel,
        "generation_id": job["generation_id"],
        "prompt_version": job["prompt_version"],
        "visual_bible_version": job["visual_bible_version"],
        "provider": meta["provider"],
        "model": meta["model"],
        "seed": meta["seed"],
        "width": meta["width"],
        "height": meta["height"],
        "sha256": job["output"]["sha256"],
        "generated_at": job["generated_at"],
        "caption": scene["caption"],
        "caption_style": scene["caption_style"],
        "duration_seconds": scene["duration_seconds"],
        "regeneration_rules": scene["regeneration_rules"],
        "regeneration_count": attempt - 1,
        "prompt_corrected": job["prompt_corrected"],
        "authority_issues": job["authority_issues"],
        "validation": job["validation"],
    }


def _write_outputs(project_dir, package, images, provider):
    project_dir = Path(project_dir)
    for rec in images:
        rec["continuity_validation"] = validate_continuity(rec, images)
    manifest = {
        "project_id": package["project_id"],
        "story_id": package["story_id"],
        "title": package["title"],
        "generated": _now(),
        "provider": provider.name,
        "model": provider.model,
        "scene_count": len(images),
        "images": images,
    }
    errors = validate(manifest, load_schema("image-manifest.schema.json"))
    if errors:
        raise PackageInvalid([Issue("manifest-schema", BLOCKER, e) for e in errors])
    _save_json(project_dir / MANIFEST_PATH, manifest)

    image_package = {
        "project_id": package["project_id"],
        "story_id": package["story_id"],
        "title": package["title"],
        "generated": manifest["generated"],
        "scene_count": len(images),
        "aspect_ratio": package["visual_bible"]["aspect_ratio"],
        "status": "pass" if all(
            r["validation"]["status"] == "pass"
            and r["continuity_validation"]["status"] == "pass" for r in images) else "fail",
        "images": [{
            "scene_id": r["scene_id"], "scene_number": r["scene_number"],
            "file": r["file"], "caption": r["caption"],
            "caption_style": r["caption_style"],
            "duration_seconds": r["duration_seconds"],
            "validation_status": r["validation"]["status"],
        } for r in images],
        "manifest": MANIFEST_PATH,
        "next_modules": ["voice-forge", "music-forge", "video-forge"],
    }
    errors = validate(image_package, load_schema("image-package.schema.json"))
    if errors:
        raise PackageInvalid([Issue("image-package-schema", BLOCKER, e) for e in errors])
    _save_json(project_dir / IMAGE_PACKAGE_PATH, image_package)
    return manifest, image_package


def run(project_dir, provider_name="mock"):
    """Full pipeline over every scene. Returns (manifest, image_package)."""
    package, issues = load_package(project_dir)
    if blockers(issues):
        raise PackageInvalid(blockers(issues))
    provider = get_provider(provider_name)
    images = [generate_scene(project_dir, package, scene, provider)
              for scene in package["scenes"]]
    return _write_outputs(project_dir, package, images, provider)


def regenerate(project_dir, scene_id, provider_name="mock"):
    """Regenerate ONLY the named scene, then re-validate it against its own
    references and neighbours. Other scenes are regenerated only if this
    change creates a real downstream conflict (the references and anchors are
    unchanged by a regeneration, so deterministically it does not)."""
    project_dir = Path(project_dir)
    package, issues = load_package(project_dir)
    if blockers(issues):
        raise PackageInvalid(blockers(issues))
    with open(project_dir / MANIFEST_PATH) as f:
        manifest = json.load(f)
    scene = next((s for s in package["scenes"] if s["scene_id"] == scene_id), None)
    if scene is None:
        raise PackageInvalid([Issue("no-such-scene", BLOCKER, scene_id)])
    idx = next(i for i, r in enumerate(manifest["images"]) if r["scene_id"] == scene_id)
    attempt = manifest["images"][idx]["regeneration_count"] + 2
    provider = get_provider(provider_name)
    manifest["images"][idx] = generate_scene(project_dir, package, scene, provider, attempt)
    return _write_outputs(project_dir, package, manifest["images"], provider)
