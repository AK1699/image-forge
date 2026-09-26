"""Mock provider: deterministic placeholder images, zero dependencies.

Same job inputs -> byte-identical PNG (the seed is derived from the job's
identity fields, including the attempt number, so a regeneration produces a
deliberately different image). Lets the whole pipeline — validation, jobs,
manifests, regeneration, traceability — be proven before a real image API is
configured."""

import hashlib
import struct
import zlib

from .base import ImageProvider

_BASE_HEIGHT = 192  # small placeholders; real providers set their own sizes


def _dims(aspect_ratio):
    w, h = (int(x) for x in aspect_ratio.split(":"))
    return max(1, round(_BASE_HEIGHT * w / h)), _BASE_HEIGHT


def _png_chunk(tag, data):
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_png(path, width, height, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
           + _png_chunk(b"IDAT", zlib.compress(raw)) + _png_chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


class MockProvider(ImageProvider):
    name = "mock"
    model = "mock-diffusion-1"

    def _seed(self, job):
        identity = "|".join([job["project_id"], job["scene_id"],
                             job["prompt_version"], str(job["attempt"])])
        return int(hashlib.sha256(identity.encode()).hexdigest()[:8], 16)

    def generate(self, job, out_path):
        seed = self._seed(job)
        rgb = ((seed >> 16) & 0xFF, (seed >> 8) & 0xFF, seed & 0xFF)
        width, height = _dims(job["aspect_ratio"])
        write_png(out_path, width, height, rgb)
        return {"provider": self.name, "model": self.model, "seed": seed,
                "width": width, "height": height}

    def validate_capabilities(self, requirements):
        gaps = []
        ar = requirements.get("aspect_ratio", "")
        if ":" not in ar or not all(p.isdigit() and int(p) > 0 for p in ar.split(":")):
            gaps.append(f"unsupported aspect_ratio {ar!r}")
        return gaps
