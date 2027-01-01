"""Configuration management for PC Agent.

Precedence (highest first):

1. Explicit keyword arguments to ``AppConfig(...)``
2. ``PC_AGENT_*`` environment variables (nested via ``__``, e.g.
   ``PC_AGENT_LOGGING__LEVEL=DEBUG``)
3. JSON configuration file (default: ``<platform config dir>/PCAgent/config.json``)
4. Built-in defaults

The JSON file is read through a custom pydantic-settings source so that the
precedence above is enforced by the settings framework itself.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Literal

import structlog
from pydantic import BaseModel, Field, PrivateAttr, ValidationError
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from pc_agent.errors import ConfigError
from pc_agent.providers.config import ConnectionConfig, ProvidersConfig
from pc_agent.providers.migration import (
    MigrationError,
    atomic_write_bytes,
    encode_document,
    migrate_providers_payload,
    needs_migration,
    write_migrated_document,
)
from pc_agent.providers.registry import (
    ConnectionResolution,
    resolved_connections,
    validate_providers,
)

logger = structlog.get_logger(__name__)

__all__ = [
    "AppConfig",
    "LoggingConfig",
    "app_config_dir",
    "config_file_path",
    "default_log_dir",
]

CONFIG_ENV_PREFIX = "PC_AGENT_"
CONFIG_FILE_NAME = "config.json"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
Environment = Literal["development", "production"]


def app_config_dir() -> Path:
    """Return the platform-specific directory for PC Agent user data."""
    if sys.platform == "win32":
        root = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return root / "PCAgent"


def config_file_path() -> Path:
    """Return the default path of the user configuration file."""
    return app_config_dir() / CONFIG_FILE_NAME


def default_log_dir() -> Path:
    """Return the default directory for log files."""
    return app_config_dir() / "logs"


class LoggingConfig(BaseModel):
    """Structured logging settings."""

    level: LogLevel = "INFO"
    directory: Path | None = None  # None -> <config dir>/logs
    console: bool = True
    json_format: bool = True
    max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    backup_count: int = Field(default=5, ge=0)


class JsonConfigFileSource(PydanticBaseSettingsSource):
    """Reads the user JSON config file; corrupt/unreadable files fall back to defaults."""

    def __init__(self, settings_cls: type[BaseSettings], path: Path) -> None:
        super().__init__(settings_cls)
        self._path = path

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        # Per-field lookup is not supported by this source; the whole file is
        # returned at once from __call__.
        return None, "", False

    def __call__(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            logger.warning(
                "config_file_corrupt",
                path=str(self._path),
                detail="invalid JSON — using built-in defaults",
            )
            return {}
        except OSError as exc:
            logger.warning(
                "config_file_unreadable",
                path=str(self._path),
                error=str(exc),
                detail="using built-in defaults",
            )
            return {}
        if not isinstance(data, dict):
            logger.warning(
                "config_file_invalid_type",
                path=str(self._path),
                detail="top-level value must be a JSON object — using built-in defaults",
            )
            return {}
        return data


def _format_validation_errors(exc: ValidationError) -> str:
    details: list[str] = []
    for err in exc.errors():
        location = ".".join(str(part) for part in err["loc"]) or "<root>"
        details.append(f"{location}: {err['msg']}")
    return "; ".join(details)


class AppConfig(BaseSettings):
    """Root application configuration."""

    app_name: str = "PC Agent"
    environment: Environment = "development"
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    # Phase 3 (S0-01 §2): additive section — absent means empty provider set,
    # so Phase 1/2 configuration files keep loading unchanged.
    providers: ProvidersConfig = Field(default_factory=ProvidersConfig)

    # Path consulted by the custom JSON source during instantiation. Set only
    # inside load(); single-threaded at startup by design.
    _active_file_path: ClassVar[Path | None] = None

    # S0-01 §4 resolution state, retained so S2 selection and status consume the
    # same outcome as load-time validation. ``None`` = not yet validated.
    _provider_resolutions: tuple[ConnectionResolution, ...] | None = PrivateAttr(default=None)
    # Snapshot of ``providers.items`` the resolutions were computed from. The
    # items list is mutable, so a cached resolution is reused only while the
    # current configuration still matches it; otherwise it is recomputed.
    _resolution_snapshot: tuple[dict[str, Any], ...] | None = PrivateAttr(default=None)

    model_config = SettingsConfigDict(
        env_prefix=CONFIG_ENV_PREFIX,
        env_nested_delimiter="__",
        extra="forbid",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # dotenv and secrets-dir sources are intentionally omitted: Phase 1
        # uses a single JSON file plus environment variables.
        path = cls._active_file_path if cls._active_file_path is not None else config_file_path()
        return (init_settings, env_settings, JsonConfigFileSource(settings_cls, path))

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        """Load configuration from *path* (or the default location).

        Raises:
            ConfigError: if the configuration contains invalid values.
        """
        target = path if path is not None else config_file_path()
        previous = cls._active_file_path
        cls._active_file_path = target
        try:
            config = cls()
        except ValidationError as exc:
            raise ConfigError(f"invalid configuration: {_format_validation_errors(exc)}") from exc
        finally:
            cls._active_file_path = previous
        # S0-01 §4 adapter resolution: known-kind rule violations raise
        # ConfigError (whole load); unknown kinds are quarantined and logged.
        config._store_resolutions(validate_providers(config.providers.items))
        return config

    def _current_snapshot(self) -> tuple[dict[str, Any], ...]:
        return tuple(item.model_dump(mode="json") for item in self.providers.items)

    def _store_resolutions(self, resolutions: Sequence[ConnectionResolution]) -> None:
        self._provider_resolutions = tuple(resolutions)
        self._resolution_snapshot = self._current_snapshot()

    @property
    def provider_resolutions(self) -> tuple[ConnectionResolution, ...]:
        """Adapter-resolution outcome for every configured connection.

        Validated lazily when the instance was not produced by :meth:`load`, so
        an unvalidated configuration can never expose providers as usable.
        Known-kind violations raise ``ConfigError`` here as well.
        """
        cached = self._provider_resolutions
        if cached is None or self._resolution_snapshot != self._current_snapshot():
            resolutions = tuple(validate_providers(self.providers.items))
            self._store_resolutions(resolutions)
            return resolutions
        return cached

    @property
    def resolved_providers(self) -> tuple[ConnectionConfig, ...]:
        """The S2 integration contract: connections eligible for binding and
        selection. Quarantined connections (unknown kind or capability) are
        excluded. Consumers must use this, not ``providers.items``, which keeps
        quarantined entries so saving the file does not drop them.
        """
        return resolved_connections(self.provider_resolutions)

    def save(self, path: Path | None = None) -> Path:
        """Persist the configuration atomically (temp file + rename).

        Returns:
            The path written to.
        """
        target = path if path is not None else config_file_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.model_dump(mode="json")
        fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
            raise
        return target


def _top_level_providers_sets_items(value: str) -> bool:
    """True when a ``PC_AGENT_PROVIDERS`` JSON value would replace the connection list.

    Only the presence of an ``items`` key matters. The value is never returned.
    Anything that cannot be read as a JSON object counts as controlling, so
    the list is never edited while it might be overridden.
    """
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return True
    if not isinstance(parsed, dict):
        return True
    return any(str(key).lower() == "items" for key in parsed)


def provider_list_override_vars(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Names of the environment variables that set the provider connection list.

    Detected: ``PC_AGENT_PROVIDERS__ITEMS`` (including indexed forms such as
    ``PC_AGENT_PROVIDERS__ITEMS__0__LABEL``), and ``PC_AGENT_PROVIDERS`` when its
    JSON contains ``items``. Matching ignores case, as pydantic-settings does.
    Other ``PC_AGENT_PROVIDERS__*`` variables, for example ``__SELECTION__MODE``,
    do not count. Only names are returned, never values.
    """
    env: Mapping[str, str] = os.environ if environ is None else environ
    names: list[str] = []
    for name, value in env.items():
        upper = name.upper()
        if upper == "PC_AGENT_PROVIDERS":
            if _top_level_providers_sets_items(value):
                names.append(name)
        elif upper == "PC_AGENT_PROVIDERS__ITEMS" or upper.startswith(
            "PC_AGENT_PROVIDERS__ITEMS__"
        ):
            names.append(name)
    return tuple(sorted(names))


def _validate_providers_section(section: Mapping[str, Any]) -> None:
    ProvidersConfig.model_validate(dict(section))


def save_provider_items(items: Sequence[ConnectionConfig], path: Path | None = None) -> Path:
    """Write the provider connection list, changing nothing else on disk.

    ``AppConfig.save`` writes the environment-merged model. A ``PC_AGENT_*``
    override would then be copied into the file and look like a saved
    setting. This function reads the raw file, replaces only
    ``providers.items``, and keeps the file's other ``providers`` keys.

    When the file still holds pre-A1 data (``role``, ``active``,
    ``selected_model`` or no ``failover``), the A1 migration runs first. The
    original is backed up to ``config.json.pre-a1.bak`` by exclusive create and
    verified before it is replaced (A1 §7.4). Otherwise the write is atomic.

    Raises:
        ConfigError: the file is not a JSON object, cannot be parsed, is from a
            newer schema version, or the result would be invalid. The file is
            left unchanged.
    """
    overrides = provider_list_override_vars()
    if overrides:
        # The list is set by the environment for this session. Writing it would
        # copy environment-supplied data into the file (F2). Nothing is written.
        raise ConfigError(
            f"the provider list is set by environment variable {', '.join(overrides)}; "
            "the file was not changed"
        )
    target = path if path is not None else config_file_path()
    try:
        original = target.read_bytes()
    except FileNotFoundError:
        original = b""
    except OSError as exc:
        raise ConfigError("configuration file could not be read; it was not changed") from exc
    try:
        raw = original.decode("utf-8") if original.strip() else ""
        parsed: Any = json.loads(raw) if raw.strip() else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError("configuration file is not valid JSON; it was not changed") from exc
    if not isinstance(parsed, dict):
        raise ConfigError("configuration file is not a JSON object; it was not changed")
    existing = parsed.get("providers")
    existing_raw: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
    if existing_raw.get("version", 1) != 1:
        raise ConfigError("configuration file was written by a newer version; it was not changed")
    legacy = bool(original.strip()) and needs_migration(existing_raw)
    providers_raw: dict[str, Any] = dict(existing_raw)
    providers_raw["items"] = [item.model_dump(mode="json") for item in items]
    providers_raw, _report = migrate_providers_payload(providers_raw)
    try:
        ProvidersConfig.model_validate(providers_raw)
    except ValidationError as exc:
        raise ConfigError("provider configuration would be invalid; it was not saved") from exc
    parsed["providers"] = providers_raw
    target.parent.mkdir(parents=True, exist_ok=True)
    if legacy:
        try:
            write_migrated_document(target, original, parsed, _validate_providers_section)
        except MigrationError as exc:
            raise ConfigError(str(exc)) from exc
    else:
        atomic_write_bytes(target, encode_document(parsed))
    return target
