# WeChat CloudRun Python code execution service
import logging
import threading
import time
from collections import deque
from flask import Flask, jsonify, request
from sandbox import MAX_CODE, run_code

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

@app.after_request
def _access_log(resp):
    app.logger.info("%s %s -> %s", request.method, request.path, resp.status_code)
    return resp

MAX_CONCURRENT = 4
RATE_WINDOW = 3
RATE_LIMIT = 4
_semaphore = threading.Semaphore(MAX_CONCURRENT)
_rate_lock = threading.Lock()
_rate_buckets = {}

def _allow(key):
    now = time.monotonic()
    with _rate_lock:
        if len(_rate_buckets) > 2000:
            for k in list(_rate_buckets.keys()):
                if now - _rate_buckets[k][-1] > RATE_WINDOW:
                    del _rate_buckets[k]
        bucket = _rate_buckets.setdefault(key, deque())
        while bucket and now - bucket[0] > RATE_WINDOW:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT:
            return False
        bucket.append(now)
        return True

@app.get("/health")
def health():
    return jsonify({"ok": True})

@app.post("/run")
def run():
    key = request.headers.get("x-wx-openid") or request.remote_addr or "unknown"
    if not _allow(key):
        return jsonify({"ok": False, "error": "RATE_LIMITED", "message": "Too fast, retry in 3s"}), 429
    if not _semaphore.acquire(blocking=False):
        return jsonify({"ok": False, "error": "BUSY", "message": "Server busy, try again"}), 429
    try:
        body = request.get_json(silent=True) or {}
        code = body.get("code", "")
        if not isinstance(code, str) or not code.strip():
            return jsonify({"ok": False, "error": "EMPTY_CODE", "message": "Empty code"}), 400
        if len(code.encode("utf-8")) > MAX_CODE:
            return jsonify({"ok": False, "error": "CODE_TOO_LARGE", "message": "Code over 32KB"}), 400
        stdin_text = body.get("stdin_text", "")
        if not isinstance(stdin_text, str) or len(stdin_text.encode("utf-8")) > 8 * 1024:
            return jsonify({"ok": False, "error": "STDIN_TOO_LARGE", "message": "stdin over 8KB"}), 400
        return jsonify(run_code(code, stdin_text))
    finally:
        _semaphore.release()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=80)
