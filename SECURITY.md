# Security considerations

This early-stage service is intended for loopback or a trusted private network only. Never expose it directly to the public Internet. Use a server-side trusted client or gateway to authenticate users, map them to opaque owner IDs and guard the shared worker token.

Use a separate data directory and restricted OS user; avoid sensitive input unless authorized. Keep dependencies patched. Do not attach real recordings, personal data, tokens, private URLs or proprietary deployment configuration to public issues. Report sensitive vulnerabilities privately to the maintainer rather than opening a public issue; a dedicated reporting channel should be configured before publication.

Known limitations: no independent security audit, no per-user authentication inside the worker, no automatic diarization, no guaranteed secure filesystem erasure. Inference is offline after model setup, and model-generated text may be inaccurate.
