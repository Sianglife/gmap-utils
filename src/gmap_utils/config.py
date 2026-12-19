"""Shared project-root .env configuration; process environment takes precedence."""

from collections import ChainMap
from dataclasses import dataclass, field
from io import StringIO
from pathlib import Path
import os
import tempfile

from dotenv.main import with_warn_for_invalid_lines
from dotenv.parser import parse_stream
from dotenv.variables import parse_variables

from .place_store import file_lock

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
SECRET_KEYS = {"MONGODB_URI", "APIFY_TOKEN"}
DEFAULTS = {
    "MONGODB_URI": "", "MONGODB_DATABASE": "", "APIFY_TOKEN": "",
    "AUTO_EXPORT_MONGO": "true", "HEADLESS": "false", "MAX_REVIEWS": "70",
    "APIFY_LANGUAGE": "en", "RICH_DETAIL": "false", "PLACES_PATH": "places.json",
}
LITERAL_SUFFIX = " # gmap-utils: literal"


def parse_bool(value):
    value = str(value).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError("布林設定必須為 true 或 false。")


@dataclass(frozen=True)
class Settings:
    uri: str = field(default="", repr=False)
    database: str = ""
    token: str = field(default="", repr=False)
    auto_export: bool = True
    headless: bool = False
    max_reviews: int = 70
    language: str = "en"
    rich_detail: bool = False
    places_path: Path = Path("places.json")

    @classmethod
    def from_values(cls, values):
        data = {**DEFAULTS, **values}
        max_reviews = int(data["MAX_REVIEWS"])
        if max_reviews < 0:
            raise ValueError("最大評論數不得小於 0。")
        if not data["APIFY_LANGUAGE"].strip() or not data["PLACES_PATH"].strip():
            raise ValueError("Apify 語言與 places 路徑不得留空。")
        return cls(
            data["MONGODB_URI"], data["MONGODB_DATABASE"], data["APIFY_TOKEN"],
            parse_bool(data["AUTO_EXPORT_MONGO"]), parse_bool(data["HEADLESS"]),
            max_reviews, data["APIFY_LANGUAGE"], parse_bool(data["RICH_DETAIL"]),
            Path(data["PLACES_PATH"]),
        )

    def redact(self, message):
        text = str(message)
        for secret in (self.uri, self.token):
            if secret:
                text = text.replace(secret, "[已遮蔽]")
        return text


def _read_env(path):
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return ""


def _file_values(content):
    values = {}
    # Match load_dotenv(override=False): earlier entries can be referenced, and
    # process variables take precedence over those entries during expansion.
    scope = ChainMap(dict(os.environ), values)
    for binding in with_warn_for_invalid_lines(parse_stream(StringIO(content))):
        if binding.key is None:
            continue
        value = binding.value
        literal = binding.original.string.rstrip().endswith("'" + LITERAL_SUFFIX)
        if value is not None and not literal:
            value = "".join(part.resolve(scope) for part in parse_variables(value))
        values[binding.key] = value
    return {key: values[key] if values.get(key) is not None else default
            for key, default in DEFAULTS.items()}


def file_values(path=ENV_PATH):
    return _file_values(_read_env(path))


def _effective_settings(values):
    return Settings.from_values({key: os.environ.get(key, value) for key, value in values.items()})


def load_settings(path=ENV_PATH, *, updates=None):
    content = _read_env(path)
    if updates:
        content = _apply_updates(content, updates)
    return _effective_settings(_file_values(content))


def overridden_keys():
    return sorted(key for key in DEFAULTS if key in os.environ)


def _apply_updates(content, updates):
    if not set(updates) <= DEFAULTS.keys():
        raise ValueError("未知的設定欄位。")

    entries = {}
    for key, value in updates.items():
        value = str(value)
        if "\n" in value or "\r" in value:
            raise ValueError("設定不得包含換行。")
        escaped = value.replace("\\", "\\\\").replace("'", "\\'")
        # python-dotenv normally expands references even inside single quotes.
        suffix = LITERAL_SUFFIX if "${" in value else ""
        entries[key] = f"{key}='{escaped}'{suffix}\n"

    lines = []
    replaced = set()
    for binding in parse_stream(StringIO(content)):
        original = binding.original.string
        if binding.key in entries:
            leading = original[:len(original) - len(original.lstrip())]
            lines.append(leading + entries[binding.key])
            replaced.add(binding.key)
        else:
            lines.append(original)
    missing = [line for key, line in entries.items() if key not in replaced]
    if missing and lines and not lines[-1].endswith("\n"):
        lines.append("\n")
    return "".join(lines + missing)


def save_settings(updates, path=ENV_PATH):
    """Atomically update recognized keys without replacing unknown .env entries."""
    if not updates:
        return load_settings(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path):
        content = _apply_updates(_read_env(path), updates)
        values = _file_values(content)
        Settings.from_values(values)
        settings = _effective_settings(values)
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".env-tmp-")
        os.close(fd)
        temporary = Path(temp_name)
        try:
            temporary.write_text(content, encoding="utf-8")
            if os.name != "nt":
                temporary.chmod(0o600)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return settings
