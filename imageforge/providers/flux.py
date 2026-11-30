"""FLUX.1 [schnell] provider via mflux (native Apple-Silicon MLX port).

Runs entirely offline/local. Because the image-forge core runs under the
system interpreter (which has no MLX), this provider never imports mflux in
process — it shells out to the `mflux-generate` CLI in a dedicated 3.12 venv
(image-forge/.venv-flux), the same isolation the video-forge Remotion renderer
uses. Gated on that venv existing via validate_capabilities, so a missing
install fails only this stage with a clear capability-gap message.

FLUX.1 [schnell] is Apache-2.0 (the only commercially-clear FLUX model) and
is guidance-distilled, so it needs only a few steps and ignores CFG/negative
prompts — we fold the scene's negative prompt into the positive prompt as an
"avoid" hint rather than relying on classifier-free guidance.
"""

import hashlib
import subprocess
from pathlib import Path

from .base import ImageProvider

# Path to the mflux CLI in the dedicated venv (image-forge/.venv-flux/bin).
_VENV_BIN = (Path(__file__).resolve().parents[2] / ".venv-flux" / "bin")
_MFLUX = _VENV_BIN / "mflux-generate"

_STEPS = 4          # schnell is distilled; 2–4 steps is the documented range
_QUANT = 4          # 4-bit weights: FLUX.1-schnell is 12B — q4 keeps the peak
                    # ~6–7 GB so it fits a 24 GB Mac without swapping (q8 ~12 GB+)
_TARGET_PIXELS = 1_048_576  # ~1 MP, FLUX's native sweet spot


def _dims(aspect_ratio):
    """Resolution at ~1 MP for the requested ratio, rounded to multiples of 16
    (FLUX's latent patch size)."""
    w, h = (int(x) for x in aspect_ratio.split(":"))
    scale = (_TARGET_PIXELS / (w * h)) ** 0.5
    def r16(v):
        return max(16, int(round(v * scale / 16)) * 16)
    return r16(w), r16(h)


class FluxProvider(ImageProvider):
    name = "flux"
    model = "flux.1-schnell"

    def _seed(self, job):
        identity = "|".join([job["project_id"], job["scene_id"],
                             job["prompt_version"], str(job["attempt"])])
        return int(hashlib.sha256(identity.encode()).hexdigest()[:8], 16)

    def _prompt(self, job):
        # FLUX schnell is guidance-distilled: it has no classifier-free guidance,
        # so it cannot act on a negative prompt — and naming banned concepts
        # (e.g. "photorealism") in an "Avoid:" clause tends to *trigger* them.
        # Style/subject locking is carried entirely by the positive prompt
        # (image-forge leads it with the authoritative STYLE + CONSISTENT
        # SUBJECTS header), so we send that verbatim and ignore the negative.
        return job["effective_prompt"]

    def validate_capabilities(self, requirements):
        gaps = []
        ar = requirements.get("aspect_ratio", "")
        if ":" not in ar or not all(p.isdigit() and int(p) > 0 for p in ar.split(":")):
            gaps.append(f"unsupported aspect_ratio {ar!r}")
        if not _MFLUX.exists():
            gaps.append(
                "mflux not installed — create image-forge/.venv-flux "
                "(python3.12 -m venv) and `pip install mflux`, or use "
                "--provider mock")
        return gaps

    def generate(self, job, out_path):
        seed = self._seed(job)
        width, height = _dims(job["aspect_ratio"])
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # mflux-generate auto-suffixes (scene-001_1.png, _2.png …) rather than
        # overwriting an existing --output path, which would silently strand a
        # regeneration. Clear the target first so it writes exactly out_path.
        out_path.unlink(missing_ok=True)
        cmd = [
            str(_MFLUX),
            "--model", "schnell",
            "--prompt", self._prompt(job),
            "--width", str(width), "--height", str(height),
            "--steps", str(_STEPS), "--seed", str(seed),
            "-q", str(_QUANT),
            "--output", str(out_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0 or not out_path.exists():
            raise RuntimeError(
                f"mflux-generate failed for {job['scene_id']} "
                f"(exit {proc.returncode}): {proc.stderr.strip()[-500:]}")
        return {"provider": self.name, "model": self.model, "seed": seed,
                "width": width, "height": height}
