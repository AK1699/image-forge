"""ComfyUI provider: real local image generation via a running ComfyUI server.

image-forge's core runs under the system interpreter (no torch/MLX). Rather
than import any model in-process, this provider talks HTTP to a ComfyUI server
that hosts the models in its own environment — the same isolation the flux
provider uses for mflux, and the Remotion renderer uses for node. The server is
expected at COMFYUI_URL (default http://127.0.0.1:8188).

It builds a standard text-to-image workflow graph (checkpoint -> CLIP encode
positive/negative -> empty latent -> KSampler -> VAE decode -> save), submits it
to /prompt, polls /history for completion, and fetches the rendered PNG from
/view. Unlike FLUX schnell, SD/SDXL checkpoints use classifier-free guidance, so
the scene's negative prompt is honoured via a second CLIP encode.

LOUD by design: if the server is unreachable or no checkpoint is installed,
validate_capabilities returns a capability gap and the stage fails with a clear
message — it never silently falls back to a placeholder.
"""

import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .base import ImageProvider

_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
# Checkpoint filename as ComfyUI sees it (models/checkpoints/<name>). Empty ->
# auto-pick the first installed checkpoint.
_CKPT = os.environ.get("COMFYUI_CKPT", "").strip()
_STEPS = int(os.environ.get("COMFYUI_STEPS", "28"))
_CFG = float(os.environ.get("COMFYUI_CFG", "6.5"))
_SAMPLER = os.environ.get("COMFYUI_SAMPLER", "dpmpp_2m")
_SCHEDULER = os.environ.get("COMFYUI_SCHEDULER", "karras")
# ~1 MP is SDXL's native sweet spot, but it peaks unified memory hard; on a
# 24 GB Mac with other apps open that tips into swap mid-sample. Configurable so
# a memory-constrained box can drop to ~0.5 MP and actually finish.
_TARGET_PIXELS = int(os.environ.get("COMFYUI_PIXELS", "1048576"))
_POLL_SECONDS = 2
_TIMEOUT_SECONDS = int(os.environ.get("COMFYUI_TIMEOUT", "600"))


def _http_json(path, payload=None, timeout=30):
    url = f"{_URL}{path}"
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    with urllib.request.urlopen(
            urllib.request.Request(url, data=data, headers=headers), timeout=timeout) as r:
        return json.loads(r.read().decode())


def _dims(aspect_ratio):
    """Resolution at ~1 MP for the ratio, rounded to multiples of 64 (SDXL's
    preferred latent granularity)."""
    w, h = (int(x) for x in aspect_ratio.split(":"))
    scale = (_TARGET_PIXELS / (w * h)) ** 0.5
    def r64(v):
        return max(64, int(round(v * scale / 64)) * 64)
    return r64(w), r64(h)


def _list_checkpoints():
    """Checkpoints the running server actually exposes, via /object_info."""
    try:
        info = _http_json("/object_info/CheckpointLoaderSimple", timeout=10)
        return info["CheckpointLoaderSimple"]["input"]["required"]["ckpt_name"][0]
    except (urllib.error.URLError, KeyError, ValueError, OSError):
        return None


class ComfyUIProvider(ImageProvider):
    name = "comfyui"
    model = "comfyui"

    def __init__(self):
        self._ckpt = None

    def _seed(self, job):
        identity = "|".join([job["project_id"], job["scene_id"],
                             job["prompt_version"], str(job["attempt"])])
        return int(hashlib.sha256(identity.encode()).hexdigest()[:8], 16) % (2 ** 32)

    def _resolve_checkpoint(self):
        if self._ckpt:
            return self._ckpt
        available = _list_checkpoints()
        if _CKPT:
            self._ckpt = _CKPT
        elif available:
            self._ckpt = available[0]
        return self._ckpt

    def validate_capabilities(self, requirements):
        gaps = []
        ar = requirements.get("aspect_ratio", "")
        if ":" not in ar or not all(p.isdigit() and int(p) > 0 for p in ar.split(":")):
            gaps.append(f"unsupported aspect_ratio {ar!r}")
        checkpoints = _list_checkpoints()
        if checkpoints is None:
            gaps.append(
                f"ComfyUI server not reachable at {_URL} — start it "
                "(`cd ~/comfyui && ./venv/bin/python main.py`), or use another provider")
        elif not checkpoints:
            gaps.append(
                "ComfyUI has no checkpoints installed — put a .safetensors model "
                "in ~/comfyui/models/checkpoints/ (e.g. SDXL), or set COMFYUI_CKPT")
        elif _CKPT and _CKPT not in checkpoints:
            gaps.append(f"COMFYUI_CKPT '{_CKPT}' not among installed checkpoints: {checkpoints}")
        return gaps

    def _workflow(self, job, seed, width, height):
        ckpt = self._resolve_checkpoint()
        prefix = f"{job['project_id']}_{job['scene_id']}_g{job['attempt']:02d}"
        return {
            "4": {"class_type": "CheckpointLoaderSimple",
                  "inputs": {"ckpt_name": ckpt}},
            "6": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": job["effective_prompt"], "clip": ["4", 1]}},
            "7": {"class_type": "CLIPTextEncode",
                  "inputs": {"text": job.get("negative_prompt", ""), "clip": ["4", 1]}},
            "5": {"class_type": "EmptyLatentImage",
                  "inputs": {"width": width, "height": height, "batch_size": 1}},
            "3": {"class_type": "KSampler",
                  "inputs": {"seed": seed, "steps": _STEPS, "cfg": _CFG,
                             "sampler_name": _SAMPLER, "scheduler": _SCHEDULER,
                             "denoise": 1.0, "model": ["4", 0],
                             "positive": ["6", 0], "negative": ["7", 0],
                             "latent_image": ["5", 0]}},
            "8": {"class_type": "VAEDecode",
                  "inputs": {"samples": ["3", 0], "vae": ["4", 2]}},
            "9": {"class_type": "SaveImage",
                  "inputs": {"filename_prefix": prefix, "images": ["8", 0]}},
        }

    @staticmethod
    def _error_message(status):
        """Pull the human-readable exception text out of a ComfyUI error status."""
        for m in status.get("messages", []):
            if isinstance(m, list) and len(m) == 2 and m[0] == "execution_error":
                d = m[1] or {}
                return d.get("exception_message") or d.get("exception_type")
        return None

    def _submit_and_wait(self, graph):
        resp = _http_json("/prompt", {"prompt": graph})
        prompt_id = resp.get("prompt_id")
        if not prompt_id:
            raise RuntimeError(f"ComfyUI rejected the workflow: {resp}")
        deadline = time.monotonic() + _TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            history = _http_json(f"/history/{prompt_id}", timeout=10)
            entry = history.get(prompt_id)
            if entry:
                status = entry.get("status", {})
                # Fail fast on an execution error instead of polling to timeout.
                if status.get("status_str") == "error" or status.get("completed") is False and status.get("status_str"):
                    msg = self._error_message(status) or status
                    raise RuntimeError(f"ComfyUI execution failed: {msg}")
                if entry.get("outputs"):
                    for node_out in entry["outputs"].values():
                        for img in node_out.get("images", []):
                            return img
                    raise RuntimeError(f"ComfyUI finished with no image (status={status})")
            time.sleep(_POLL_SECONDS)
        raise RuntimeError(f"ComfyUI timed out after {_TIMEOUT_SECONDS}s for prompt {prompt_id}")

    def generate(self, job, out_path):
        seed = self._seed(job)
        width, height = _dims(job["aspect_ratio"])
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img = self._submit_and_wait(self._workflow(job, seed, width, height))
        query = urllib.parse.urlencode(
            {"filename": img["filename"], "subfolder": img.get("subfolder", ""),
             "type": img.get("type", "output")})
        with urllib.request.urlopen(f"{_URL}/view?{query}", timeout=30) as r:
            data = r.read()
        if not data:
            raise RuntimeError(f"ComfyUI returned an empty image for {job['scene_id']}")
        with open(out_path, "wb") as f:
            f.write(data)
        return {"provider": self.name, "model": self._ckpt or "comfyui",
                "seed": seed, "width": width, "height": height}
