"""Versioned prompt files: ``<root>/<prompt_id>/v<N>.md``.

A prompt file has two sections, introduced by lines that are exactly ``# system`` and
``# user``. The user section is a template with ``{name}`` placeholders (Python
``str.format`` syntax; write ``{{`` / ``}}`` for literal braces). Prompts are never
edited in place: a change means a new ``v<N+1>.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PROMPT_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")
_VERSION_RE = re.compile(r"[1-9][0-9]*")


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    version: str
    system: str
    user_template: str

    def render_user(self, **values: Any) -> str:
        return self.user_template.format(**values)


def load_prompt(root: Path, prompt_id: str, version: str) -> Prompt:
    if not _PROMPT_ID_RE.fullmatch(prompt_id) or not _VERSION_RE.fullmatch(version):
        raise ValueError(f"invalid prompt id/version: {prompt_id!r} v{version!r}")
    path = root / prompt_id / f"v{version}.md"
    text = path.read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        header = line.strip().lower()
        if header in ("# system", "# user"):
            current = header[2:]
            sections[current] = []
        elif current is not None:
            sections[current].append(line)
    if set(sections) != {"system", "user"}:
        raise ValueError(f"{path}: needs exactly a '# system' and a '# user' section")
    return Prompt(
        prompt_id=prompt_id,
        version=version,
        system="\n".join(sections["system"]).strip(),
        user_template="\n".join(sections["user"]).strip(),
    )


def latest_version(root: Path, prompt_id: str) -> str:
    versions = [int(p.stem[1:]) for p in (root / prompt_id).glob("v*.md") if p.stem[1:].isdigit()]
    if not versions:
        raise FileNotFoundError(f"no prompt versions for {prompt_id}")
    return str(max(versions))
