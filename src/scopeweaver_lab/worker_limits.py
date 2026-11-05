"""Trusted bounds for the two-read local CPU experiment, not the adapter CLI."""

# A slow CPU can need several minutes to ingest the native Worker tool schema.
# Keep planning + tool results + final model consumption inside one approved run.
RUN_SECONDS = 900
AGENT_SECONDS = 720
MAX_REQUESTS = 2
