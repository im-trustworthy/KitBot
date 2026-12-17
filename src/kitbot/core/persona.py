"""Personas: plain YAML files that set the bot's name, trigger words and voice.

A persona's ``system_prompt`` may say ``{name}`` wherever the bot's name belongs, so the same
persona works under any name the owner picks.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, replace
from importlib import resources
from pathlib import Path

import yaml

BUILTIN_PREFIX = "builtin:"
NAME_RE = re.compile(r"[^\W\d_][\w '-]{1,31}")
# The persona fields that config.yaml's ``personality`` section (and the dashboard) can change.
TUNABLE = ("system_prompt", "temperature", "top_p", "max_reply_chars", "trigger_anywhere")


class PersonaError(ValueError):
    pass


@dataclass(frozen=True)
class Persona:
    name: str
    trigger_words: tuple[str, ...]
    system_prompt: str
    temperature: float = 0.7
    max_reply_chars: int = 800
    trigger_anywhere: bool = False
    top_p: float | None = None

    @classmethod
    def from_dict(cls, data: dict, source: str = "persona") -> Persona:
        if not isinstance(data, dict):
            raise PersonaError(f"{source}: expected a mapping at the top level")
        missing = [k for k in ("name", "system_prompt") if not data.get(k)]
        if missing:
            raise PersonaError(f"{source}: missing required field(s): {', '.join(missing)}")
        triggers = data.get("trigger_words") or [data["name"]]
        if isinstance(triggers, str):
            triggers = [triggers]
        triggers = tuple(str(t).strip().lower() for t in triggers if str(t).strip())
        if not triggers:
            raise PersonaError(f"{source}: trigger_words must contain at least one word")
        temperature = float(data.get("temperature", 0.7))
        if not 0.0 <= temperature <= 2.0:
            raise PersonaError(f"{source}: temperature must be between 0 and 2")
        top_p = data.get("top_p")
        if top_p is not None:
            top_p = float(top_p)
            if not 0.0 < top_p <= 1.0:
                raise PersonaError(f"{source}: top_p must be above 0 and at most 1")
        max_chars = int(data.get("max_reply_chars", 800))
        if max_chars < 50:
            raise PersonaError(f"{source}: max_reply_chars must be at least 50")
        return cls(
            name=str(data["name"]).strip(),
            trigger_words=triggers,
            system_prompt=str(data["system_prompt"]).strip(),
            temperature=temperature,
            max_reply_chars=max_chars,
            trigger_anywhere=bool(data.get("trigger_anywhere", False)),
            top_p=top_p,
        )

    def tuned(self, changes: dict | None, source: str = "personality") -> Persona:
        """This persona with the non-empty values in ``changes`` (config.yaml's
        ``personality`` section) put in place, checked like any persona file."""
        changes = {k: v for k, v in (changes or {}).items() if k in TUNABLE and v is not None}
        if not changes:
            return self
        data = asdict(self)
        data["trigger_words"] = list(self.trigger_words)
        data.update(changes)
        return Persona.from_dict(data, source)

    @property
    def prompt(self) -> str:
        """The system prompt with ``{name}`` filled in."""
        return self.system_prompt.replace("{name}", self.name)

    def renamed(self, name: str) -> Persona:
        """The same persona under another name, which also becomes its only trigger word."""
        name = " ".join(str(name).split())
        if not NAME_RE.fullmatch(name):
            raise PersonaError(
                f"name '{name}' won't work: use 2 to 32 letters, digits, spaces, hyphens or "
                "apostrophes, starting with a letter"
            )
        return replace(self, name=name, trigger_words=(name.lower(),))

    @property
    def max_output_tokens(self) -> int:
        # About four characters per token, with headroom so the model can finish a sentence.
        return max(64, int(self.max_reply_chars / 3))


def builtin_persona_names() -> list[str]:
    root = resources.files("kitbot.personas")
    names = [p.name[:-5] for p in root.iterdir() if p.name.endswith(".yaml")]
    names += [
        f"examples/{p.name[:-5]}"
        for p in root.joinpath("examples").iterdir()
        if p.name.endswith(".yaml")
    ]
    return sorted(names)


def load_persona(ref: str | None) -> Persona:
    """Load a persona from a file path, or from a built-in name such as ``default``."""
    ref = (ref or "default").strip()
    if ref.startswith(BUILTIN_PREFIX):
        ref = ref[len(BUILTIN_PREFIX) :]
    path = Path(ref).expanduser()
    if path.suffix in (".yaml", ".yml") and path.exists():
        text, source = path.read_text(encoding="utf-8"), str(path)
    else:
        name = ref[:-5] if ref.endswith(".yaml") else ref
        resource = resources.files("kitbot.personas").joinpath(f"{name}.yaml")
        if not resource.is_file():
            known = ", ".join(builtin_persona_names())
            raise PersonaError(f"persona '{ref}' not found; give a YAML path or one of: {known}")
        text, source = resource.read_text(encoding="utf-8"), f"built-in persona '{name}'"
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PersonaError(f"{source}: invalid YAML: {exc}") from exc
    return Persona.from_dict(data, source)
