# Security & Execution Safety Policy / 安全策略与执行红线

Koyori is an auditable desktop & real-time game automation runtime designed around **explicit human authorization, strict separation of planning and actuation, and verifiable execution outcomes**.

---

## 1. Non-Negotiable Architectural Red Lines

Koyori intentionally enforces the following safety boundaries in source code and automated architecture guards:

1. **Zero Kernel / Memory / Anti-Cheat Bypass**
   - Koyori uses **only standard, documented user-mode OS APIs** (Win32 `SendInput`, Windows Graphics Capture, DXGI Desktop Duplication, UI Automation).
   - Koyori does **not** include kernel drivers, process memory readers/patchers, DLL injection, HID spoofing, CAPTCHA solvers, or anti-cheat bypass mechanisms. Pull requests attempting to add any of these will be rejected.
2. **Unique Runner & Explicit Human Approval**
   - Natural language replies, LLM drafts, MCP clients, Companion chats, NodeSpecs, and Capability Maps hold **zero execution or physical-input authority**.
   - Generated Blueprint v2 proposals stay pending until explicitly reviewed and approved by the local user; live physical input requires separate explicit authorization and exact window binding.
3. **Freshness, Human Takeover & Terminal Key Release**
   - Actions fail closed on stale frames, window identity drift, or revoked authorization.
   - Human mouse/keyboard takeover immediately interrupts active actuation; terminal cleanup verifies key release (`held_keys == []`) and enters safety isolation if release cannot be confirmed.
4. **Cloud Privacy & Token Budget Circuit-Breaker**
   - Outbound cloud LLM requests are blocked by default until the user explicitly grants consent (with separate per-turn consent required before uploading any screenshot).
   - Companion cloud drafting enforces a user-configurable session Token Budget circuit-breaker and strips sensitive local paths and window handles from outbound context.

---

## 2. Responsible Use

Users are solely responsible for ensuring that their use of Koyori complies with applicable laws, software licenses, and game/service Terms of Service. Koyori is intended for offline/single-player games, local LAN/sandbox arenas, accessibility assistance, automated UI testing, and benign desktop productivity workflows.

---

## 3. Reporting a Vulnerability

If you discover a security or safety-boundary bug (for example: bypassing real-input authorization, leaking local secrets/paths in outbound cloud payloads, or failing to release held keys on abort):

- **Do not open a public issue with exploit details.**
- Please use GitHub **Private Vulnerability Reporting** (Security Advisories) on this repository, or contact the maintainer directly via GitHub profile channels.
- Include reproduction steps, affected file paths, and impact on authorization or input-release invariants.
