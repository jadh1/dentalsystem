# 0052 — Sign release images keylessly and attach a signed SBOM

- **Status:** accepted
- **Date:** 2026-12-12
- **Deciders:** Engineering (Stage B, master ledger SB-2/SB-3)
- **Tags:** security, ci, release

## Context

`release.yml` builds and publishes `ghcr.io/<repo>-backend`/`-frontend` as
multi-arch manifest lists on every `v*` tag, but ships them with no
provenance signal at all — a self-hoster pulling the image has no way to
confirm it was actually built by this repo's own workflow rather than
pushed by anyone with write access to the GHCR package, and no visibility
into what's inside the image without pulling and inspecting it by hand.

## Decision

Sign every published manifest list with `cosign`'s keyless flow (Sigstore
Fulcio + Rekor, via the job's own GitHub OIDC token) and attach an SPDX
SBOM as a second, separately signed in-toto attestation — both keyed off
the manifest list's own digest (`containerimage.descriptor.digest` from
`docker buildx imagetools create --metadata-file`), not either per-arch
image's digest, so the signature covers exactly what `image:tag` actually
resolves to.

## Consequences

### Good

- No signing key exists anywhere to generate, store, rotate, or leak —
  the certificate is short-lived and bound to this exact workflow run
  (repo + ref + commit), which `cosign verify`'s
  `--certificate-identity-regexp`/`--certificate-oidc-issuer` checks.
- The SBOM is itself signed, not just attached — a self-hoster verifying
  it gets "built by this workflow" and "contains exactly this" as one
  cryptographically-linked claim, not two independently-trusted files.
- Zero new secrets in the repo or its GitHub environment — only the
  `id-token: write` permission, which GitHub issues per-run.

### Bad / accepted trade-offs

- Every image pull now has two extra OCI referrers (signature +
  attestation) in the registry — negligible storage cost, not a runtime
  cost (nothing is verified automatically; it's opt-in on the puller's
  side).
- `anchore/sbom-action` re-pulls the already-pushed image to scan it
  (via the existing `docker/login-action` session) — adds build time to
  the `merge` job, not the `build` job, so it doesn't slow the per-arch
  matrix.

## Alternatives considered

- **A static cosign key pair committed/stored as a repo secret** —
  rejected: a long-lived private key is exactly the thing keyless signing
  exists to avoid; it would need manual rotation and a leak would be
  silent.
- **`docker scout`/Grype for SBOM instead of Syft (`anchore/sbom-action`)**
  — rejected: no specific advantage for this repo's two plain
  Python/Node-based images, and `anchore/sbom-action` already produces
  SPDX JSON, the format most downstream SBOM tooling expects.

## How to verify the rule still holds

- `.github/workflows/release.yml`'s `merge` job: `Sign the manifest list`,
  `Generate SBOM`, `Attest and sign the SBOM` steps must run for both
  matrix entries (`backend`, `frontend`) on every tagged release.
- `cosign verify`/`cosign verify-attestation` against the published image
  (commands generated into every release's own notes, see the `release`
  job's "Verifying a pulled image" section) must succeed.

## References

- `.github/workflows/release.yml`
- Master ledger SB-2 (image signing), SB-3 (SBOM generation)
- https://docs.sigstore.dev/cosign/signing/overview/ (keyless signing)
