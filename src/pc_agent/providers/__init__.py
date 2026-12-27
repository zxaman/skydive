"""Cloud LLM provider layer (Phase 3, ADR-008) — configuration, errors,
credentials, capability records and URL policy. Cloud-first: no local
models or Ollama. Adapters, transport and selection arrive in S2+.

Submodules are imported explicitly (no re-exports here) so importing the
package stays cheap and free of Qt, network and credential-store side
effects.
"""
