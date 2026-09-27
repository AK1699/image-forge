"""Image Forge acceptance tests. Run: python3 -m unittest discover tests

Uses the real Story Forge sample package (tests/fixtures/sample-package.json)
so the tests prove the module consumes the actual boundary contract."""

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from imageforge import authority, manual, pipeline  # noqa: E402
from imageforge.errors import PackageInvalid, blockers  # noqa: E402
from imageforge.package_io import load_package  # noqa: E402
from imageforge.providers import get_provider  # noqa: E402
from imageforge.validator import validate, load_schema  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "sample-package.json"


def make_project(mutate=None):
    """Copy the sample package into a fresh fake project directory."""
    tmp = Path(tempfile.mkdtemp(prefix="imageforge-test-"))
    package = json.loads(FIXTURE.read_text())
    if mutate:
        mutate(package)
    (tmp / "reports").mkdir()
    (tmp / "reports" / "package.json").write_text(json.dumps(package))
    return tmp


class TestPackageValidation(unittest.TestCase):
    def test_sample_package_is_valid(self):
        tmp = make_project()
        try:
            package, issues = load_package(tmp)
            self.assertEqual(blockers(issues), [])
            self.assertEqual(package["scene_count"], len(package["scenes"]))
        finally:
            shutil.rmtree(tmp)

    def test_missing_scene_is_a_blocker(self):
        tmp = make_project(lambda p: p["scenes"].pop(2))
        try:
            _, issues = load_package(tmp)
            codes = {i.code for i in blockers(issues)}
            self.assertIn("scene-order", codes)
            self.assertIn("scene-count", codes)
        finally:
            shutil.rmtree(tmp)

    def test_bad_neighbour_is_a_blocker(self):
        def mutate(p):
            p["scenes"][0]["regeneration_rules"]["neighbours"] = ["scene-999"]
        tmp = make_project(mutate)
        try:
            _, issues = load_package(tmp)
            self.assertIn("bad-neighbour", {i.code for i in blockers(issues)})
        finally:
            shutil.rmtree(tmp)


class TestAuthorityHierarchy(unittest.TestCase):
    def test_contradiction_detected_and_corrected(self):
        package = json.loads(FIXTURE.read_text())
        scene = package["scenes"][0]
        # simulate prose drift: prompt no longer carries the references
        scene["image_prompt"] = "A person sits at a table in a room, soft light."
        issues, corrections = authority.check_scene(scene)
        self.assertTrue(issues, "contradiction must be detected, not silently resolved")
        self.assertTrue(any(i.code == "prompt-contradicts-reference" for i in issues))
        effective, corrected = authority.build_effective_prompt(scene, corrections)
        self.assertTrue(corrected)
        self.assertIn("AUTHORITATIVE CONTINUITY", effective)
        # the authoritative facts (hierarchy levels 1-2) beat the prose
        self.assertTrue(any(c in effective for c in corrections))

    def test_faithful_prompt_is_untouched(self):
        package = json.loads(FIXTURE.read_text())
        scene = package["scenes"][0]
        # real Story Forge prompts embed descriptors verbatim: no major issues
        issues, _ = authority.check_scene(scene)
        self.assertFalse([i for i in issues if i.severity == "major"],
                         [i.message for i in issues if i.severity == "major"])


class TestMockProvider(unittest.TestCase):
    def test_deterministic_generation(self):
        provider = get_provider("mock")
        job = {"project_id": "P", "scene_id": "scene-001",
               "prompt_version": "abc", "attempt": 1, "aspect_ratio": "9:16"}
        tmp = Path(tempfile.mkdtemp())
        try:
            m1 = provider.generate(job, tmp / "a.png")
            m2 = provider.generate(job, tmp / "b.png")
            self.assertEqual(m1["seed"], m2["seed"])
            self.assertEqual((tmp / "a.png").read_bytes(), (tmp / "b.png").read_bytes())
            # a regeneration (new attempt) produces a different image
            m3 = provider.generate({**job, "attempt": 2}, tmp / "c.png")
            self.assertNotEqual(m1["seed"], m3["seed"])
        finally:
            shutil.rmtree(tmp)

    def test_capabilities(self):
        provider = get_provider("mock")
        self.assertEqual(provider.validate_capabilities({"aspect_ratio": "9:16"}), [])
        self.assertTrue(provider.validate_capabilities({"aspect_ratio": "banana"}))


class TestFullRun(unittest.TestCase):
    def setUp(self):
        self.tmp = make_project()
        self.manifest, self.image_package = pipeline.run(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_every_scene_generated_and_validated(self):
        n = self.manifest["scene_count"]
        self.assertEqual(len(self.image_package["images"]), n)
        for rec in self.manifest["images"]:
            self.assertTrue((self.tmp / rec["file"]).exists())
            self.assertEqual(rec["validation"]["status"], "pass")
            self.assertEqual(rec["continuity_validation"]["status"], "pass")
        self.assertEqual(self.image_package["status"], "pass")

    def test_traceability_complete(self):
        for rec in self.manifest["images"]:
            for field in ("generation_id", "prompt_version", "visual_bible_version",
                          "provider", "model", "seed", "generated_at", "sha256",
                          "regeneration_count"):
                self.assertIn(field, rec, field)
            job_file = self.tmp / pipeline.JOBS_DIR / f"{rec['generation_id']}.json"
            self.assertTrue(job_file.exists())

    def test_outputs_validate_against_schemas(self):
        self.assertEqual(validate(self.manifest, load_schema("image-manifest.schema.json")), [])
        self.assertEqual(validate(self.image_package, load_schema("image-package.schema.json")), [])

    def test_regenerate_only_the_failed_scene(self):
        before = {r["scene_id"]: r["sha256"] for r in self.manifest["images"]}
        manifest2, _ = pipeline.regenerate(self.tmp, "scene-003")
        after = {r["scene_id"]: r["sha256"] for r in manifest2["images"]}
        self.assertNotEqual(before["scene-003"], after["scene-003"])
        for sid in before:
            if sid != "scene-003":
                self.assertEqual(before[sid], after[sid], f"{sid} must be untouched")
        rec = next(r for r in manifest2["images"] if r["scene_id"] == "scene-003")
        self.assertEqual(rec["regeneration_count"], 1)
        self.assertEqual(rec["continuity_validation"]["status"], "pass")

    def test_scene_generated_independently(self):
        package, _ = load_package(self.tmp)
        rec = pipeline.generate_scene(self.tmp, package, package["scenes"][4],
                                      get_provider("mock"))
        self.assertEqual(rec["scene_id"], "scene-005")
        self.assertEqual(rec["validation"]["status"], "pass")


class TestManualWorkflow(unittest.TestCase):
    def setUp(self):
        self.tmp = make_project()
        self.package = json.loads(FIXTURE.read_text())

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def _drop_incoming(self, scene_id, content_tag="v1"):
        from imageforge.providers.mock import write_png
        incoming = self.tmp / manual.INCOMING_DIR
        incoming.mkdir(parents=True, exist_ok=True)
        shade = sum(ord(c) for c in scene_id + content_tag) % 255
        write_png(incoming / f"{scene_id}.png", 108, 192, (shade, shade, shade))

    def test_export_prompts(self):
        path, count = manual.export_prompts(self.tmp)
        self.assertEqual(count, self.package["scene_count"])
        text = path.read_text()
        for scene in self.package["scenes"]:
            self.assertIn(scene["scene_id"], text)
        self.assertIn("Negative prompt", text)

    def test_ingest_full_and_single_scene(self):
        for scene in self.package["scenes"]:
            self._drop_incoming(scene["scene_id"])
        manifest, image_package = manual.ingest(self.tmp)
        self.assertEqual(image_package["status"], "pass")
        self.assertTrue(all(r["provider"] == "manual" for r in manifest["images"]))
        for rec in manifest["images"]:
            self.assertTrue((self.tmp / rec["file"]).exists())
            self.assertIn("generation_id", rec)
        # targeted manual regeneration: only scene-002 changes
        before = {r["scene_id"]: r["sha256"] for r in manifest["images"]}
        self._drop_incoming("scene-002", content_tag="v2")
        manifest2, _ = manual.ingest(self.tmp, "scene-002")
        after = {r["scene_id"]: r["sha256"] for r in manifest2["images"]}
        self.assertNotEqual(before["scene-002"], after["scene-002"])
        for sid in before:
            if sid != "scene-002":
                self.assertEqual(before[sid], after[sid])
        rec = next(r for r in manifest2["images"] if r["scene_id"] == "scene-002")
        self.assertEqual(rec["regeneration_count"], 1)

    def test_ingest_missing_image_is_a_blocker(self):
        self._drop_incoming("scene-001")
        with self.assertRaises(PackageInvalid) as ctx:
            manual.ingest(self.tmp)
        self.assertTrue(any(i.code == "image-missing" for i in ctx.exception.issues))


try:
    import PIL  # noqa: F401
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False


@unittest.skipUnless(HAVE_PIL, "Pillow not installed (use image-forge/.venv)")
class TestCaptions(unittest.TestCase):
    def test_burn_captions(self):
        from imageforge import captions
        from imageforge.providers.mock import write_png
        tmp = make_project()
        try:
            package = json.loads(FIXTURE.read_text())
            ip = {"images": []}
            for s in package["scenes"][:3]:
                f = f"images/{s['scene_id']}.png"
                (tmp / "images").mkdir(exist_ok=True)
                write_png(tmp / f, 540, 960, (238, 231, 216))
                ip["images"].append({"scene_id": s["scene_id"], "file": f,
                                     "caption": s["caption"]})
            ip["images"][1]["caption"] = ""  # copy-through path
            (tmp / "reports" / "image-package.json").write_text(json.dumps(ip))
            out_dir, count, _ = captions.burn(tmp)
            self.assertEqual(count, sum(1 for r in ip["images"] if r["caption"].strip()))
            for r in ip["images"]:
                self.assertTrue((out_dir / f"{r['scene_id']}.png").exists())
            # captioned image differs from source; copy-through is identical
            src0 = (tmp / ip["images"][0]["file"]).read_bytes()
            self.assertNotEqual(src0, (out_dir / "scene-001.png").read_bytes())
            src1 = (tmp / ip["images"][1]["file"]).read_bytes()
            self.assertEqual(src1, (out_dir / "scene-002.png").read_bytes())
        finally:
            shutil.rmtree(tmp)


class TestErrorPaths(unittest.TestCase):
    def test_run_refuses_invalid_package(self):
        tmp = make_project(lambda p: p["scenes"].pop(0))
        try:
            with self.assertRaises(PackageInvalid):
                pipeline.run(tmp)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
