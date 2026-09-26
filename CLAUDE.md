# image-forge

Scene image generation module of the Creative Minds ecosystem. Unlike
story-forge, this module is deterministic Python (`imageforge/`), not AI
stages — do not add headless Claude calls to the pipeline; creative reasoning
happened upstream in story-forge.

Hard rules:

- **Input is the package contract only.** Image Forge consumes
  `reports/package.json` and must never read Story Forge internal state
  (`scenes/`, `prompts/`, `context/`, `story/`).
- **Source-of-truth hierarchy** (locked; see `imageforge/authority.py`):
  regeneration_rules > structured continuity references > scene constraints >
  image_prompt prose > image-model defaults. Contradictions are logged and
  corrected deterministically — never silently resolved in favour of prose.
- **Provider independence.** All provider-specific code lives behind
  `imageforge.providers.ImageProvider` (generate / regenerate /
  validate_capabilities / get_metadata). The core pipeline never imports a
  concrete provider. `mock` is the reference implementation.
- **Scene-level regeneration only.** One failed scene never regenerates the
  story or the other scenes.
- **Traceability is never lost:** every image records project/story/scene ids,
  generation_id, prompt_version, visual_bible_version, provider, model, seed,
  timestamp, validation results, regeneration_count.
- Vendored `schemas/` mirror the canonical contracts in
  `creative-minds/schemas/` — change them there first, then sync the copies.

Run tests with `python3 -m unittest discover tests` (stdlib only, no deps).
