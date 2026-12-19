# ADR-002: Configuration and logging approach

- **Status:** Accepted
- **Date:** 2026-12-19
- **Phase:** 1

## Context

The app must persist user settings, support environment overrides for
development/CI, produce debuggable logs across future worker threads, and fail
readably on bad configuration — without adding heavy infrastructure.

## Decision

**Configuration**
- `pydantic-settings` `AppConfig` with strict validation (`extra="forbid"`,
  `Literal` enums, bounded numerics).
- Precedence: **init kwargs > `PC_AGENT_*` env vars > JSON file > defaults**.
- The JSON file (`<config dir>/PCAgent/config.json`) is injected as a **custom
  settings source** (`JsonConfigFileSource`), so precedence is enforced by the
  settings framework, not hand-rolled merging.
- Corrupt/unreadable/non-object files → warning + defaults (never crash).
  Invalid *values* → `ConfigError` with field-level messages (fail fast).
- Saves are atomic: temp file in same directory → `fsync` → `os.replace`.

**Logging**
- `structlog` configured over **stdlib logging** with `stdlib.LoggerFactory`:
  one pipeline, caplog-friendly, extra kwargs allowed.
- Rotating JSON-lines file (`pc-agent.log`, 10 MB × 5) + optional console.
- `setup_logging()` is **idempotent**: re-setup replaces only handlers it
  previously installed (supports early init + re-init with resolved config).
- Global `sys.excepthook` / `threading.excepthook` route uncaught exceptions
  into the same pipeline (nothing dies silently).

## Consequences

- One JSON file is the single source of persisted truth; env vars beat it —
  matching 12-factor expectations and making CI/test isolation trivial.
- dotenv and secrets-dir sources are deliberately omitted (Phase 1 scope);
  secrets get a dedicated design later (Windows Credential Manager).
- Every future module logs structured events (`event`, `level`, `timestamp`,
  context fields) rather than free-text lines.
