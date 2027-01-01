# Karma OpenTranscript

A small, self-hosted HTTP transcription worker for applications that need to turn audio and video into editable, time-coded documents without uploading recordings to a hosted speech API.

This is an experimental independent component of a previously tested private transcription pilot. This standalone edition is new; broad public adoption and external production usage have not been established. It uses faster-whisper and a separately installed CTranslate2 model. It is not a new speech-recognition model.

## Features
- A persistent SQLite job queue, one CPU inference process at a time; model memory is released when the process exits.
- Audio extraction from supported common media formats; 50 MiB and 15-minute limits.
- Timestamped transcript, original text preserved independently of user corrections, and manually editable speaker labels.
- TXT and DOCX exports, playback audio and partial-content range support.
- Auto-expiry: audio after 7 days, completed or failed jobs after 30 days, and manual deletion. Cleanup runs hourly while the service is running. Files and SQLite records are not a guarantee of forensic erasure: filesystem snapshots/backups may retain copies.
- A warning for some repeated final segments. Review output against audio; speech recognition can be wrong.

**No automatic diarization yet.** The model does not distinguish speakers. Labels start as Unassigned and can be edited. The worker is designed for local or trusted private networking, not a public-facing server. It is not a complete multi-tenant identity provider.

## Quick start
Requires Python 3.11 for the reference installation and a supported CPU. Other versions may work; see the installed platform requirements of the dependencies.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
# Download a compatible CTranslate2 model separately; verify its license first.
# Example (downloads model files; no audio is uploaded):
python -c "from huggingface_hub import snapshot_download; snapshot_download('Systran/faster-whisper-small', local_dir='model')"
export TRANSCRIPTION_MODEL_PATH="$PWD/model"
export TRANSCRIPTION_DATA="$PWD/data"
export TRANSCRIPTION_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
python worker.py
```

The service defaults to 127.0.0.1:18765. For a trusted private network deployment, the operator must explicitly set ALLOW_PRIVATE_NETWORK=1, configure an appropriate bind address, and ensure the service is not publicly reachable. Use TLS and a trusted authenticated gateway for remote clients. Do not expose the shared token in browser JavaScript or logs. Separate data directories per service instance; one process per directory.

## API

The client must supply Authorization: Bearer <token> and X-Owner: <64 lowercase hex characters>. The token belongs to a trusted server-side client; X-Owner is an opaque identifier assigned by that client to identify an authorized user. This is not a standalone user authentication system. Any caller who has the shared token can claim any owner identifier.

In a local shell with the token exported, choose a random owner identifier once and retain it safely for subsequent requests:

```sh
OWNER="$(python -c 'import secrets; print(secrets.token_hex(32))')"
BASE=http://127.0.0.1:18765
curl -fsS "$BASE/jobs" -H "Authorization: Bearer $TRANSCRIPTION_TOKEN" -H "X-Owner: $OWNER" -H 'X-Filename: sample.wav' -H 'X-Language: auto' --data-binary @sample.wav
```

Use the returned id as JOB. Poll GET until status is ready or failed. Requests to all paths require both headers.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | /jobs | media bytes; X-Filename (URL-encoded basename); X-Language: auto, en, ru or uz |
| GET | /jobs | list this owner's jobs |
| GET | /jobs/{id} | status and, when ready, original and editable blocks |
| PUT | /jobs/{id} | JSON object {"blocks": [...]} with same number of blocks and new text/speaker strings |
| GET | /jobs/{id}/audio | normalized WAV; simple byte ranges supported |
| GET | /jobs/{id}/txt | current transcript |
| GET | /jobs/{id}/docx | current transcript in Word format |
| DELETE | /jobs/{id} | remove a completed, failed or queued job; processing jobs cannot be deleted |

An edited block contains start and end seconds (immutable), text and speaker. Edits do not change the original. Input should have one audio stream. Queue capacity is 10 jobs per owner and 20 total, including retained jobs.

## Testing

```sh
python -m unittest -v test_export
# Optional real local-model API smoke test (use only a recording you may process):
python test_api.py --model /path/to/ct2-model --audio /path/to/synthetic.wav
```

The smoke test starts a temporary local worker with freshly generated credentials and a temporary data directory, exercises upload, queue, exports, editing and access isolation, then stops the process.

## Privacy and security
Model inference is local and uses local model files only; downloading dependencies or models is a separate setup operation. Recordings must be supplied with permission. Operators are responsible for restricted access, encryption at rest where required, retention and deletion, appropriate backups, and patching dependencies. Do not submit confidential recordings as issue attachments. This software has not undergone an independent security audit.

## Project status and contribution
Early-stage release candidate. Current maintenance priorities: reproducible install on supported CPU platforms, robust decoding, timestamp accuracy, and optional diarization after testing. Reproducible bug reports, synthetic fixtures and small, focused fixes are welcome after the repository is published. No external API or deployment credentials are required.

Uses [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) and PyAV. Model weights and media are not distributed with this project; independently licensed dependencies and models retain their own terms.
