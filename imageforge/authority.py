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


def build_effective_prompt(scene, corrections):
    """Deterministic correction: the prompt actually sent to the provider.
    Unchanged when the prose already carries every authoritative fact."""
    if not corrections:
        return scene["image_prompt"], False
    block = (
        "\n\nAUTHORITATIVE CONTINUITY — overrides any conflicting prose above "
        "(authority: regeneration_rules > structured references > scene constraints > prose):\n"
        + "\n".join(f"- {c}" for c in corrections)
    )
    return scene["image_prompt"] + block, True
