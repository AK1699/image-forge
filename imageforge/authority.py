"""The source-of-truth rule, locked in.

image_prompt is optimised for generation but is NOT authoritative. On any
conflict the hierarchy is:

    1. regeneration_rules
    2. structured continuity references
    3. scene constraints (camera, lighting, aspect_ratio, caption)
    4. image_prompt prose
    5. image-model defaults

A contradiction is never silently resolved in favour of prose: it is logged
as an Issue, and the prompt is corrected deterministically by appending an
AUTHORITATIVE CONTINUITY block built from the structured data.

Detection is lexical (token overlap between a reference fact and the prompt).
That catches omission/drift — a prompt that stopped carrying a descriptor —
which is exactly the failure mode of prose duplication. Semantic contradiction
detection on generated pixels is a later, provider/vision concern.
"""

import re

from .errors import Issue, MAJOR, MINOR

AUTHORITY_HIERARCHY = [
    "regeneration_rules",
    "structured continuity references",
    "scene constraints",
    "image_prompt",
    "image-model defaults",
]

_STOPWORDS = {
    "with", "that", "this", "from", "into", "over", "under", "their", "there",
    "them", "then", "than", "have", "been", "being", "because", "where",
    "when", "which", "while", "still", "very", "just", "only", "some", "same",
    "each", "both", "down", "onto", "near", "beside", "against", "across",
}

# reference fields whose facts the prompt must carry, per reference kind
_SIGNATURE_FIELDS = {
    "character_references": ("hair", "face", "clothing"),
    "animal_references": ("markings", "coat"),
    "object_references": ("colour", "state_in_scene"),
}

PRESENCE_THRESHOLD = 0.5


def _tokens(text):
    return {t for t in re.findall(r"[a-z0-9']+", text.lower())
            if len(t) > 3 and t not in _STOPWORDS}


def presence(fact, prompt_tokens):
    """Fraction of a fact's significant tokens present in the prompt."""
    toks = _tokens(fact)
    if not toks:
        return 1.0
    return len(toks & prompt_tokens) / len(toks)


def check_scene(scene):
    """Compare the prose prompt against the structured authority levels.
    Returns (issues, corrections): corrections are authoritative fact lines
    to append deterministically."""
    prompt_tokens = _tokens(scene["image_prompt"])
    issues, corrections = [], []

    def check_fact(fact, label, severity):
        if fact and presence(fact, prompt_tokens) < PRESENCE_THRESHOLD:
            issues.append(Issue(
                code="prompt-contradicts-reference", severity=severity,
                message=f"prose prompt does not carry authoritative fact — {label}: {fact[:120]}",
                scene_id=scene["scene_id"]))
            corrections.append(f"{label}: {fact}")

    # level 1: regeneration_rules
    for fact in scene["regeneration_rules"]["must_match"]:
        check_fact(fact, "must_match", MAJOR)
    # level 2: structured continuity references
    for kind, fields in _SIGNATURE_FIELDS.items():
        for ref in scene.get(kind, []):
            name = ref.get("name") or ref.get("id") or kind
            for fld in fields:
                check_fact(ref.get(fld, ""), f"{name} {fld}", MAJOR)
    for anchor in scene["continuity_anchors"]:
        check_fact(anchor, "continuity anchor", MINOR)
    return issues, corrections


def _dedup(parts):
    """Order-preserving, case-insensitive dedup of non-empty strings."""
    seen, out = set(), []
    for p in parts:
        p = (p or "").strip()
        key = p.lower()
        if p and key not in seen:
            seen.add(key)
            out.append(p)
    return out


_FIELD_CAP = 160  # keep each descriptor compact so the lock leads, not bloats


def style_lock(visual_bible):
    """One dominant positive style directive built from the visual bible, led
    by the medium so it is the same first tokens in every scene. Positive-only
    on purpose: guidance-distilled models (e.g. FLUX schnell) ignore negatives,
    so style must be carried by the positive prompt."""
    if not visual_bible:
        return ""
    parts = ([visual_bible.get("medium")]
             + list(visual_bible.get("style_keywords") or []))
    return ", ".join(_dedup(parts))


def _subject_names(scene):
    """Just the names of the recurring characters/animals, for the composition
    line (e.g. 'The boy, The dog')."""
    names = []
    for kind in ("character_references", "animal_references"):
        for ref in scene.get(kind, []):
            n = (ref.get("name") or "").strip()
            if n:
                names.append(n)
    return names


def subject_lock(scene):
    """Canonical compact descriptor per recurring subject, from the same
    structured signature fields the authority check guards — identical in every
    scene, so the character/animal reads the same frame to frame."""
    lines = []
    for kind, fields in _SIGNATURE_FIELDS.items():
        for ref in scene.get(kind, []):
            name = ref.get("name") or ref.get("id") or kind
            facts = [ref.get(f, "").strip()[:_FIELD_CAP] for f in fields if ref.get(f)]
            if facts:
                lines.append(f"{name} — " + "; ".join(facts))
    return lines


def setting_lock(scene):
    """Canonical setting line from the scene's location_reference, so the
    environment is rendered as the painted background instead of blank space.
    Consistent across scenes that share a location."""
    loc = scene.get("location_reference") or {}
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    name = (loc.get("name") or "").strip()
    desc = (loc.get("description") or "").strip()[:300]
    line = ": ".join(p for p in (name, desc) if p)
    return line


def build_effective_prompt(scene, corrections, visual_bible=None):
    """The prompt actually sent to the provider. Leads with an authoritative
    STYLE + CONSISTENT SUBJECTS header (identical every scene) so style and
    character do not drift, then the scene prose, then any correction block.
    Falls back to prose-only when no visual_bible is supplied."""
    header = ""
    style = style_lock(visual_bible)
    if style:
        header += ("STYLE — applies to the whole frame, identical across every "
                   f"scene: {style}.\n\n")

    # One integrated composition line naming who is where, so the model places
    # the characters INSIDE the setting instead of fixating on a lone labelled
    # block (a standalone SETTING renders an empty room; standalone SUBJECTS
    # render a floating portrait). Names come from the structured refs; the
    # detailed descriptors follow as consistency notes, then the scene prose.
    subject_names = _subject_names(scene)
    location_name = (((scene.get("location_reference") or {}) if not
                     isinstance(scene.get("location_reference"), list)
                     else (scene.get("location_reference") or [{}])[0])
                     .get("name", "")).strip()
    who = ", ".join(subject_names)
    if who or location_name:
        comp = "COMPOSITION — the frame must show "
        comp += (f"{who} together" if who else "the scene")
        if location_name:
            comp += f" inside {location_name}, with the location clearly painted as the background"
        header += comp + ".\n\n"

    setting = setting_lock(scene)
    subjects = subject_lock(scene)
    notes = ([f"Setting: {setting}"] if setting else []) + subjects
    if notes:
        header += ("CONSISTENT DETAILS — keep these identical in every scene:\n"
                   + "\n".join(f"- {n}" for n in notes) + "\n\n")

    prompt = (header + "SCENE:\n" + scene["image_prompt"]) if header else scene["image_prompt"]

    if corrections:
        prompt += (
            "\n\nAUTHORITATIVE CONTINUITY — overrides any conflicting prose above "
            "(authority: regeneration_rules > structured references > scene constraints > prose):\n"
            + "\n".join(f"- {c}" for c in corrections)
        )
    return prompt, bool(header or corrections)


def merge_negatives(scene_negative, visual_bible):
    """Scene negative plus the visual bible's negative keywords, deduped. Kept
    for provider-agnostic correctness even though guidance-distilled models
    ignore it — a future CFG-capable provider will use it."""
    parts = [scene_negative] + list((visual_bible or {}).get("negative_keywords") or [])
    return ", ".join(_dedup(parts))
