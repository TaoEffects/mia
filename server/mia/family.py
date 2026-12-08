"""famille.toml: the models of the menu, and for each person their colour, features and models."""
import logging
import math
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

FEATURES = ("web", "reflexion", "images", "pdf", "devis", "mail", "files", "photos", "demarches", "annonces", "lecture", "papiers")
TEXT_SIZES = ("normal", "grand", "tres-grand")
WEB_MODES = ("button", "auto")
# The router preset that runs mia.gent and the Blender scenes by default (Qwen4 since 4/12; Gemma 4 12B before).
DEFAULT_ENGINE = "qwen4-35b-a3b"
NEUTRAL = {"color": "#8B5CF6", "on_color": "#FFFFFF"}  # someone not in the file


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    engine: str
    kind: str = "text"  # text or image
    context: int = 32768  # tokens the model can read (llama.cpp ctx-size in /srv/llm/models.ini)
    about: str = ""  # what it is for (French), told to the models in their instructions
    about_ja: str = ""
    speed: int | None = None  # tokens per second measured on the PS5, an indication only
    icon: str = ""  # local asset in web/public/models
    temperature: float | None = None
    personal_prompt: str = field(default="", repr=False)  # private, never serialized to the interface
    vision: bool = False  # can see photos (the preset has an mmproj in /srv/llm/models.ini)


@dataclass(frozen=True)
class Person:
    color: str
    fill: str
    on_color: str
    features: tuple[str, ...]  # what they may have
    models: tuple[str, ...]  # their menu (image models only while « images » is on)
    extra_models: tuple[str, ...]  # also in the menu when switched on in Réglages
    web_mode: str  # default Internet mode
    colours: tuple[tuple[str, str, str, str], ...] = ()  # (id, color, fill, on_color) this person may pick instead
    display_name: str = ""  # shown in the app instead of the account name (« ミカ »)
    hello: tuple[str, ...] = ()  # welcome line(s): one, or morning / afternoon / evening
    hello_sub: tuple[str, ...] = ()
    text_size: str = "normal"


class Family:
    def __init__(self, data: dict, prompts_dir: Path | None = None):
        self.models = {}
        self._hidden = set()
        directory = (prompts_dir or Path("data/prompts")).resolve()
        for id, raw in data.get("models", {}).items():
            config = dict(raw)
            filename = config.pop("prompt_file", None)
            if filename is not None:
                # Resolve links as well as '..'; no private path or exception text in diagnostics.
                if not isinstance(filename, str) or not filename or Path(filename).is_absolute():
                    raise ValueError(f"model {id}: invalid prompt_file")
                try:
                    target = (directory / filename).resolve()
                    target.relative_to(directory)
                except (ValueError, OSError, RuntimeError):
                    raise ValueError(f"model {id}: prompt_file outside private directory") from None
                try:
                    config["personal_prompt"] = target.read_text(encoding="utf-8").strip()
                except (OSError, UnicodeError):
                    self._hidden.add(id)
                    logging.getLogger(__name__).warning("model %s hidden: private prompt unavailable", id)
            temperature = config.get("temperature")
            if temperature is not None and (isinstance(temperature, bool) or not isinstance(temperature, (int, float))
                                            or not math.isfinite(temperature) or not 0 <= temperature <= 2):
                raise ValueError(f"model {id}: temperature must be between 0 and 2")
            self.models[id] = Model(id=id, **config)
        for m in self.models.values():
            if m.kind not in ("text", "image"):
                raise ValueError(f"model {m.id}: kind must be text or image")
        self._defaults = data.get("defaults", {})
        self._palette = data.get("palette", {})
        self._people = {email.lower(): self._person(email, p) for email, p in data.get("people", {}).items()}
        self._nobody = self._person("(unknown)", NEUTRAL)

    @classmethod
    def load(cls, path: Path, prompts_dir: Path | None = None) -> "Family":
        with open(path, "rb") as f:
            return cls(tomllib.load(f), prompts_dir)

    def person(self, email: str) -> Person:
        return self._people.get(email.lower(), self._nobody)

    def for_user(self, user) -> Person:
        # Accounts created in Mia never inherit a named person's private tools or personal configuration.
        if user["managed_defaults"]:
            return replace(self._nobody, features=tuple(f for f in self._nobody.features if f not in ("mail", "devis")))
        return self.person(user["email"])

    def _person(self, who: str, p: dict) -> Person:
        get = lambda key, default=(): p.get(key, self._defaults.get(key, default))  # noqa: E731
        palette = self._palette
        colours = tuple((c, palette[c]["color"], palette[c].get("fill", palette[c]["color"]), palette[c]["on_color"])
                        for c in palette)
        person = Person(color=p["color"], fill=p.get("fill", p["color"]), on_color=p["on_color"], colours=colours,
                        display_name=p.get("display_name", ""), hello=tuple(p.get("hello", ())),
                        hello_sub=tuple(p.get("hello_sub", ())), text_size=get("text_size", "normal"),
                        features=tuple(get("features")), models=tuple(get("models")),
                        extra_models=tuple(get("extra_models")), web_mode=get("web_mode", "button"))
        for f in person.features:
            if f not in FEATURES:
                raise ValueError(f"{who}: unknown feature {f!r}")
        for m in person.models + person.extra_models:
            if m not in self.models:
                raise ValueError(f"{who}: unknown model {m!r}")
        if person.text_size not in TEXT_SIZES:
            raise ValueError(f"{who}: text_size must be one of {TEXT_SIZES}")
        if person.web_mode not in WEB_MODES:
            raise ValueError(f"{who}: web_mode must be one of {WEB_MODES}")
        return replace(person, models=tuple(m for m in person.models if m not in self._hidden),
                       extra_models=tuple(m for m in person.extra_models if m not in self._hidden))
