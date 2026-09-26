# image-forge

Scene image generation — a module of the
[Creative Minds](https://github.com/AK1699/creative-minds) ecosystem.

Image Forge consumes the Story Forge **package contract**
(`reports/package.json`) — a single self-contained file — and produces
validated, fully traceable scene images plus a deterministic output manifest
(`reports/image-package.json`) for downstream modules (voice-forge,
music-forge, video-forge). It never reads Story Forge's internal state.

## Pipeline

```
PACKAGE INPUT
  → package / schema / reference / scene-ordering validation
  → generation planning (authority check, deterministic prompt correction)
  → scene-by-scene generation (provider abstraction)
  → output validation → continuity validation
  → targeted scene regeneration when required
  → images/manifest.json + reports/image-package.json
```

## Source-of-truth rule

`image_prompt` is optimised for generation but is **not** authoritative. On
conflict: **regeneration_rules > structured continuity references > scene
constraints > image_prompt > image-model defaults.** Contradictions are logged
per job and corrected deterministically by appending an authoritative
continuity block to the effective prompt — never silently resolved in favour
of prose.

## Usage

```bash
python3 -m imageforge validate <project_dir>
python3 -m imageforge run <project_dir> [--provider mock]
python3 -m imageforge regenerate <project_dir> scene-003 [--provider mock]
```

Regeneration touches only the named scene, then re-validates it against its
references and neighbours. Providers implement
`imageforge.providers.ImageProvider`; `mock` generates deterministic
placeholder PNGs so the whole architecture is provable before a real image
API is configured.

## Manual workflow (until a real provider is connected)

```bash
python3 -m imageforge export-prompts <project_dir>
# → reports/manual-prompts.md: effective prompt + negative prompt per scene.
#   Generate each image in any tool, save as images/incoming/scene-001.png
#   (png/jpg/webp), then:
python3 -m imageforge ingest <project_dir>              # all scenes
python3 -m imageforge ingest <project_dir> --scene scene-003   # redo one
```

Ingested images get the same validation, traceability (provider `manual`),
manifest and image package as automated generation — downstream modules see
no difference.

Tests: `python3 -m unittest discover tests` (stdlib only).
