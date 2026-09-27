"""Image Forge CLI.

Usage:
  python3 -m imageforge validate <project_dir>
  python3 -m imageforge run <project_dir> [--provider mock]
  python3 -m imageforge regenerate <project_dir> <scene_id> [--provider mock]
  python3 -m imageforge export-prompts <project_dir>
  python3 -m imageforge ingest <project_dir> [--scene scene-003]
"""

import argparse
import sys

from . import captions, manual, pipeline
from .errors import PackageInvalid, blockers
from .package_io import load_package


def _print_issues(issues):
    for i in issues:
        where = f" [{i.scene_id}]" if i.scene_id else ""
        print(f"  {i.severity}{where} {i.code}: {i.message}")


def cmd_validate(args):
    package, issues = load_package(args.project_dir)
    _print_issues(issues)
    if blockers(issues):
        print("✗ package invalid")
        sys.exit(1)
    print(f"✓ package valid — {package['scene_count']} scenes, "
          f"story {package['story_id']} \"{package['title']}\"")


def cmd_run(args):
    manifest, image_package = pipeline.run(args.project_dir, args.provider)
    corrected = sum(1 for r in manifest["images"] if r["prompt_corrected"])
    print(f"✓ generated {manifest['scene_count']} scenes "
          f"({manifest['provider']}/{manifest['model']}), "
          f"{corrected} prompt(s) deterministically corrected")
    print(f"✓ image package: {pipeline.IMAGE_PACKAGE_PATH} [{image_package['status']}]")


def cmd_regenerate(args):
    manifest, image_package = pipeline.regenerate(args.project_dir, args.scene_id, args.provider)
    rec = next(r for r in manifest["images"] if r["scene_id"] == args.scene_id)
    print(f"✓ regenerated {args.scene_id} (attempt {rec['regeneration_count'] + 1}, "
          f"seed {rec['seed']}) — validation: {rec['validation']['status']}, "
          f"continuity: {rec['continuity_validation']['status']}")


def cmd_export_prompts(args):
    path, count = manual.export_prompts(args.project_dir)
    print(f"✓ wrote {count} scene prompts to {manual.PROMPTS_MD}")
    print(f"  generate each image by hand, save as {manual.INCOMING_DIR}/<scene_id>.png,")
    print(f"  then run: python3 -m imageforge ingest {args.project_dir}")


def cmd_ingest(args):
    manifest, image_package = manual.ingest(args.project_dir, args.scene)
    which = args.scene or f"all {manifest['scene_count']} scenes"
    print(f"✓ ingested {which} (provider: manual)")
    print(f"✓ image package: {pipeline.IMAGE_PACKAGE_PATH} [{image_package['status']}]")
    for rec in manifest["images"]:
        if rec["validation"]["status"] == "fail":
            fails = [c for c in rec["validation"]["checks"] if c["status"] == "fail"]
            print(f"  ✗ {rec['scene_id']}: " + "; ".join(f"{c['check']} ({c['detail']})" for c in fails))


def cmd_captions(args):
    out_dir, count, warnings = captions.burn(args.project_dir, args.font)
    print(f"✓ captioned {count} scene(s) → {captions.CAPTIONED_DIR}/ (uncaptioned scenes copied through)")
    for w in warnings:
        print(f"  ⚠ {w}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="imageforge")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name, fn, extra in (("validate", cmd_validate, ()),
                            ("run", cmd_run, ()),
                            ("regenerate", cmd_regenerate, ("scene_id",))):
        p = sub.add_parser(name)
        p.add_argument("project_dir")
        for e in extra:
            p.add_argument(e)
        p.add_argument("--provider", default="mock")
        p.set_defaults(func=fn)
    p = sub.add_parser("export-prompts")
    p.add_argument("project_dir")
    p.set_defaults(func=cmd_export_prompts)
    p = sub.add_parser("ingest")
    p.add_argument("project_dir")
    p.add_argument("--scene", default=None, help="ingest only this scene_id (manual regeneration)")
    p.set_defaults(func=cmd_ingest)
    p = sub.add_parser("captions")
    p.add_argument("project_dir")
    p.add_argument("--font", default=None, help="path to a .ttf/.ttc to use for every caption")
    p.set_defaults(func=cmd_captions)
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except PackageInvalid as e:
        _print_issues(e.issues)
        print("✗ aborted")
        sys.exit(1)


if __name__ == "__main__":
    main()
