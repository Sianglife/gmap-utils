"""Shared project-root .env configuration; process environment takes precedence."""

from dataclasses import dataclass, field
from pathlib import Path
import os
import tempfile

from dotenv import dotenv_values, set_key
from .place_store import file_lock

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"
SECRET_KEYS = {"MONGODB_URI", "APIFY_TOKEN"}
DEFAULTS = {
    "MONGODB_URI": "", "MONGODB_DATABASE": "", "APIFY_TOKEN": "",
    "AUTO_EXPORT_MONGO": "true", "HEADLESS": "false", "MAX_REVIEWS": "70",
    "APIFY_LANGUAGE": "en", "RICH_DETAIL": "false", "PLACES_PATH": "places.json",
}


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


def file_values(path=ENV_PATH):
    raw = dotenv_values(path, encoding="utf-8-sig", interpolate=False) if path.exists() else {}
    return {key: raw.get(key) if raw.get(key) is not None else default
            for key, default in DEFAULTS.items()}


def load_settings(path=ENV_PATH):
    values = file_values(path)
    return Settings.from_values({key: os.environ.get(key, value) for key, value in values.items()})


def overridden_keys():
    return sorted(key for key in DEFAULTS if key in os.environ)


def save_settings(updates, path=ENV_PATH):
    """Atomically update recognized keys without replacing unknown .env entries."""
    if not set(updates) <= DEFAULTS.keys():
        raise ValueError("未知的設定欄位。")
    updates = {key: str(value) for key, value in updates.items()}
    if any("\n" in value or "\r" in value for value in updates.values()):
        raise ValueError("設定不得包含換行。")
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path):
        Settings.from_values({**file_values(path), **updates})
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".env-tmp-")
        os.close(fd)
        temporary = Path(temp_name)
        try:
            if path.exists():
                temporary.write_text(path.read_text(encoding="utf-8-sig"), encoding="utf-8")
            for key, value in updates.items():
                # Serialize once because set_key's automatic escaping varies by version.
                escaped = value.replace("\\", "\\\\").replace("'", "\\'")
                set_key(str(temporary), key, f"'{escaped}'", quote_mode="never", encoding="utf-8")
            if os.name != "nt":
                temporary.chmod(0o600)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return load_settings(path)
