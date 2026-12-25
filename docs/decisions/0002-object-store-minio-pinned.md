# ADR-0002: Object store — MinIO pinned after upstream EOL

**Status:** Superseded by [ADR-0006](0006-static-snapshot-only.md) (accepted 2026-12-23)

## Context
The stack calls for MinIO (S3-compatible) to hold original PDFs and parsed output. The MinIO community edition went into maintenance mode in late 2025: no more official binaries or container images, and the upstream repository was archived in February 2026. It no longer receives upstream security fixes.

## Decision
- Keep MinIO. Use a free, vendor-maintained image (Chainguard `cgr.dev/chainguard/minio`) **pinned by digest**. If no pinnable free image is available, build from the last upstream commit.
- All application code reaches storage through **boto3's S3 API only**: no MinIO SDK, no MinIO-specific features.
- MinIO is bound to localhost and used only for local development and the pipeline. It is never exposed publicly.

## Consequences
- Swapping to SeaweedFS, Garage or a cloud bucket changes only Compose and environment variables, not code.
- The image digest must be reviewed and bumped deliberately; this is listed as a known risk in the README.
