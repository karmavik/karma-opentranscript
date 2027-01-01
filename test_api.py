"""Run against synthetic/non-sensitive audio and a local model. No remote service."""
import argparse
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zipfile import ZipFile

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--language", default="auto")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="opentranscript-test-") as data:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        token, owner, other = (secrets.token_hex(32) for _ in range(3))
        env = dict(os.environ, TRANSCRIPTION_DATA=data, TRANSCRIPTION_MODEL_PATH=str(args.model.resolve()),
                   TRANSCRIPTION_TOKEN=token, TRANSCRIPTION_BIND="127.0.0.1", PORT=str(port),
                   HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
        proc = subprocess.Popen([sys.executable, "-u", str(Path(__file__).with_name("worker.py"))], env=env)
        def request(path, method="GET", body=None, headers=None, who=owner, authenticated=True):
            defaults = {"X-Owner": who}
            if authenticated:
                defaults["Authorization"] = "Bearer " + token
            req = Request(f"http://127.0.0.1:{port}" + path, data=body, method=method, headers={**defaults, **(headers or {})})
            try:
                with urlopen(req, timeout=60) as response:
                    return response.status, response.read()
            except HTTPError as exc:
                return exc.code, exc.read()
        def obj(path, **kw):
            status, body = request(path, **kw)
            return status, json.loads(body)
        try:
            for _ in range(30):
                try:
                    if request("/jobs")[0] == 200:
                        break
                except (URLError, OSError):
                    if proc.poll() is not None:
                        raise AssertionError("Worker exited prematurely")
                    time.sleep(1)
            else:
                raise AssertionError("Worker did not start")
            assert request("/jobs", authenticated=False)[0] == 403
            assert obj("/jobs", who=other) == (200, {"jobs":[]})
            assert request("/jobs", method="POST", body=b"bad", headers={"X-Filename":"../unsafe.wav"})[0] == 400
            status, result = obj("/jobs", method="POST", body=args.audio.read_bytes(),
                                 headers={"X-Filename":quote("synthetic" + args.audio.suffix), "X-Language":args.language})
            assert status == 202, result
            job = "/jobs/" + result["id"]
            assert request(job, who=other)[0] == 404
            for _ in range(180):
                status, result = obj(job)
                assert status == 200
                if result["status"] in ("ready", "failed"):
                    break
                time.sleep(2)
            assert result["status"] == "ready", result.get("error")
            assert result["original"] == result["blocks"] and len(result["blocks"]) > 0
            assert all(b["speaker"] == "Unassigned" and b["end"] >= b["start"] >= 0 for b in result["blocks"])
            assert request(job+"/audio", headers={"Range":"bytes=0-63"})[0] == 206
            updated = [dict(b) for b in result["blocks"]]
            updated[0]["text"] += " Smoke test."
            updated[0]["speaker"] = "Reviewer"
            payload = json.dumps({"blocks":updated}).encode()
            assert request(job, method="PUT", body=payload)[0] == 200
            assert obj(job)[1]["original"] == result["original"]
            assert obj(job)[1]["blocks"] == updated
            assert b"Smoke test." in request(job+"/txt")[1]
            status, doc = request(job+"/docx")
            assert status == 200
            with ZipFile(io.BytesIO(doc)) as archive:
                assert archive.testzip() is None
                ET.fromstring(archive.read("word/document.xml"))
                assert b"Smoke test." in archive.read("word/document.xml")
            assert request(job, method="DELETE")[0] == 200
            assert request(job)[0] == 404
            print("PASS: real inference, owner isolation, invalid upload, range playback, immutable original, editable labels/text, both exports and deletion")
            print("Detected language:", result.get("detected"), "duration:", result.get("duration"), "blocks:",len(updated))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
if __name__ == "__main__":
    main()
