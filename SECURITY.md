# Security Notes

## Verified (evidence-based)

- Auth: `RASP_API_KEY` env required (fail-closed); `X-API-Key` header only; constant-time comparison; missing/invalid => 401 before scraping/DNS/outbound work.
- SSRF: centralized `guard.py` validates/normalizes URLs, allows only http/https + ports 80/443, blocks private/loopback/link-local/multicast/reserved/non-public/metadata/transition IPv6 targets, resolves and validates all DNS answers, connects to validated IPs (DNS rebinding/TOCTOU mitigation), preserves TLS verification/SNI/Host, validates redirects (bounded), enforces timeouts/size limits.
- Cache isolation: protected responses use `Cache-Control: private, no-store` (no shared CDN caching).
- Input validation: centralized length/encoding/control-char/param/number validation; invalid/oversized/ambiguous input rejected with 400 before blocking/outbound work.
- Errors: centralized sanitized error handling; no raw exceptions/stack traces/internal host/IP/path/secret details in client responses; debug disabled.
- Supply chain: pinned runtime/dev/CI deps; hash-verified lockfiles; pip-audit CI workflow (pinned actions SHAs).

## Production verification (controlled smoke)

- `GET /` and `GET /health`: 200, `private, no-store`.
- Unauthenticated/invalid-key protected request: 401, sanitized body, `private, no-store`.
- Previously exposed historical key: rejected by production (401). Newly configured secret: accepted (200). Secret values are not recorded in repo/docs.
- Malformed/unsupported/oversized inputs: 400, sanitized body.

## Accepted residual risks / infrastructure limitations

- **Historical git exposure:** an old hardcoded fallback key exists in git history (removed from tracked code). History was not rewritten (no explicit approval). Key must remain revoked everywhere; rotate if any doubt remains.
- **Vercel secret rotation scope:** production rejection/acceptance was smoke-tested; other environments/accounts cannot be verified from this repo/session.
- **Rate limiting:** best-effort, in-memory, per-instance (Vercel serverless cold starts/scale-out reset state). Client IP uses trusted platform headers (`x-real-ip`, `x-vercel-forwarded-for`) and falls back to socket IP; raw `x-forwarded-for` is not trusted for identity.
- **Generic `/link` fetcher:** authenticated, SSRF-guarded public fetch by design; can consume bounded egress if a valid key is abused.
- **CI visibility:** workflow is configured and commands were verified locally; GitHub Actions run status should be confirmed in GitHub for the latest commit.
