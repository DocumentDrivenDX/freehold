# AGENTS.md
## Comment and suppression contract
- Comments are only for URL-backed external quirks, Rust `// SAFETY:` notes, `@covers`/`ADR-`/`CONTRACT-`/`TD-` references where non-obvious, public API docs for externally consumed libraries, license headers, and build directives.
- Every suppression carries a reason; never add a blanket `#[allow]`.
- No history, bead IDs, review findings, dividers, commented-out code, or unlinked TODOs.
