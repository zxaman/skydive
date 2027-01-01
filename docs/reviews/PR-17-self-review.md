# PR #17 — Documented self-review (NOT an independent review)

- **PR:** #17, "Phase 3 S1: provider URL validation, destination policy and S0 corrections"
- **State at review:** MERGED into `main` at `fd2b38c`. Not modified by this review.
- **Reviewer:** the author's own agent session (self-review). **Not independent.**
- **Basis for self-review:** the user has no second GitHub account and explicitly accepted a documented self-review as the substitute for item B1 (user message, this session).
- **Scope reviewed:** all commits merged by PR #17: `07078b7`, `63b28f6` (S1 provider foundation); `780d56d` (Windows SID lookup fix); `864d111` (orb IPC frame fix).
- **Code changed by this review:** none. Probe scripts lived in `/tmp` only.

## 1. Method

1. Read the S1 modules: `providers/urls.py`, `providers/config.py`, `providers/importer.py`, `providers/credentials.py`, `providers/registry.py`, `providers/pool.py`, `providers/checkpoint.py`, `providers/status.py`, `providers/capabilities.py`, `providers/errors.py`, `redaction.py`.
2. Ran the existing S1 tests on Linux: `pytest tests/unit -k "provider or credman or redaction or s1 or checkpoint"` → **1065 passed, 1 skipped** (the skipped test is the Windows CredMan smoke test, which needs Windows).
3. Ran targeted probes that exercise the S0-05 rules directly (not through the existing tests). Results are in section 3.

## 2. Limitations of this review

- It is not independent. The same author wrote the code and this review.
- Linux only. The Windows CredMan paths and the Windows `getaddrinfo` numeric-IPv4 behaviour were not executed here (the S1 notes list numeric-IPv4 Windows behaviour as unverified).
- Probes covered the rules listed in section 3, not every branch of the S0-05 §8 test matrix. That matrix belongs to S2.
- DNS pinning, redirect refusal, global in-flight limits and halt protection across processes are **not part of S1**. They are documented S2/S5 items, so this review does not assess them.

## 3. Findings

| ID | Area | Result | Evidence (probe, Linux) |
|---|---|---|---|
| F1 | Metadata denylist, IPv4 | **Pass** | `169.254.169.254`, `169.254.170.2`, `100.100.100.200`, `192.0.0.192`, `168.63.129.16` all rejected (`UrlValidationError`) |
| F2 | Metadata denylist, IPv6 and hostnames | **Pass** | `[fd00:ec2::254]`, `metadata.google.internal`, `METADATA.GOOG`, `metadata.goog.` (trailing dot) all rejected |
| F3 | Bare `metadata` host | **Accepted by design** | Accepted, as approved. Reconfirm if the decision is revisited |
| F4 | Numeric IPv4 obfuscation | **Pass** (loopback variants) | `0x7f.0.0.1`, `2130706433`, `127.1`, `0177.0.0.1`, `0x7f000001` all rejected when private networks are not allowed. Not tested with `allow_private_network=True` |
| F5 | IPv4 embedded in IPv6 | **Pass** | `::ffff:169.254.169.254`, `::169.254.169.254`, `2002:a9fe:a9fe::1`, `64:ff9b::a9fe:a9fe` all classified private |
| F6 | Bracketed IPv6 | **Pass** | Valid literal accepted (`[2606:4700:4700::1111]`). Unterminated bracket, missing bracket and trailing junk rejected. Loopback IPv6 requires the private flag |
| F7 | Scheme and userinfo | **Pass** | `http://` rejected unless the insecure flag is set. `file://` and `ftp://` rejected. `user:pw@host` rejected |
| F8 | Destination policy | **Pass** | All-or-nothing: `[8.8.8.8, 169.254.169.254]` rejected as a whole. `0.0.0.0`, multicast always denied. Loopback denied without the flag, allowed with it |
| F9 | Query redaction | **Pass** | `key`, `api_key`, `Token`, `access_token` redacted. `max_tokens` and `input_tokens` preserved (the approved redaction exception) |
| F10 | Free-text redaction | **Pass** | `Bearer …` and `api_key` values redacted. `max_tokens` preserved |
| F11 | Secrets in error text | **Pass** (tested cases) | Userinfo and malformed-URL errors do not echo the password or the `api_key` value |
| F12 | Privilege flags on import | **Pass** | Import forces both flags false (unit tests `test_import_strips_both_privilege_flags`, `test_both_privilege_flags_are_false_after_import_*`) |
| F13 | Secret material in config | **Pass** | Config export contains only references; test `test_config_export_contains_refs_but_no_secret_material` |
| F14 | Fragment in URL | **Minor** | `https://host/v1#frag` is accepted and the fragment is dropped silently. Not security-relevant; a rejection or a note would be clearer |
| F15 | Redaction marker encoding | **Cosmetic** | Redacted query values render as percent-encoded markers (`%2A%2A%2AREDACTED%2A%2A%2A`). Readability only |
| F16 | Trailing-dot hostnames | **Pass** | `API.Example.com.` canonicalised to `api.example.com` |

**Blocking defects found in the S1 surface tested: none.**

## 4. Non-code findings (process)

- **P1.** PR #17 merged without an independent review. The merge followed the user's explicit instruction (`PROJECT_STATUS` and PR comment record it).
- **P2.** ADR-008 is still `Proposed — not accepted`, and the S0 set (`docs/phase3/`) still says "DRAFT — awaiting approval", even though S0 was merged (PRs #15 and #16). S1 was built before that approval was recorded. This is the same as blocker B2.
- **P3.** ADR-009 (durable billing-safety state) is `Proposed`, pending independent review. It governs S5, not S1, but the review is still open.
- **P4.** `PROJECT_STATUS.md` on `main` still describes S4.5.3 as awaiting PR #14. The correction (`5654bcb`) is on the working branch, not on `main`.
- **P5.** PR #17 also contains the SID and IPC fixes (`780d56d`, `864d111`). Those are Phase 2 fixes, not S1. They were tested on Linux and were user-reported on Windows.

## 5. Accepted risk

Because no independent review was done, the following risks remain:

1. Errors in S1 security logic that the author shares a blind spot for will not be caught.
2. Behaviour that differs on Windows (numeric IPv4 parsing, CredMan) is covered only by user-reported runs, not by an independent check.
3. Known S2 gaps (DNS pinning, redirect refusal, in-flight limits) are not yet implemented, so the S1 validator alone is not the complete defence.

The user accepted these risks on this basis.

## 6. Status of B1

- The user accepted a documented self-review as the substitute. **B1 is satisfied only by this user waiver. It is not satisfied by an independent review.** The record must say so.
- The original requirement of an independent review is **not met**.
- ADR-009 remains pending review; that is a separate item.

## 7. Verdict

No blocking security or correctness defect was found in the S1 provider URL, destination, redaction, import, and credential-reference surface during this self-review. The review is limited as described in section 2 and is not a substitute for independent review.
