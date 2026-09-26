"""Error model: every problem is an Issue with a machine code and a severity.

blocker  -> the affected unit (package or scene) must not proceed
major    -> proceed only after deterministic correction; always logged
minor    -> logged only
"""

from dataclasses import dataclass, asdict

BLOCKER = "blocker"
MAJOR = "major"
MINOR = "minor"


@dataclass
class Issue:
    code: str          # machine-readable, e.g. "prompt-contradicts-reference"
    severity: str      # blocker | major | minor
    message: str
    scene_id: str = ""

    def to_dict(self):
        return asdict(self)


def blockers(issues):
    return [i for i in issues if i.severity == BLOCKER]


class PackageInvalid(Exception):
    def __init__(self, issues):
        self.issues = issues
        super().__init__(f"{len(issues)} blocking issue(s)")
