"""Reconcile an early Codex weekly reset with this hub's routing state."""
import datetime
import http.client
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlencode

PORT = 8317
WORK = "self_serve_business_prolite"
WEEK = 604800


def api(method, path, data=None):
    key = (Path(os.environ["CREDENTIALS_DIRECTORY"]) / "management").read_text().strip()
    conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        conn.request(method, "/v8/management/" + path,
                     None if data is None else json.dumps(data),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"management HTTP {response.status}")
        return json.load(response)
    finally:
        conn.close()


def accounts():
    files = api("GET", "credentials")["files"]
    codex = [f for f in files if f.get("provider") == "codex" and f["disabled"] is False]
    work, = [f for f in codex if f.get("id_token", {}).get("plan_type") == WORK
             and f.get("priority", 0) > 0]
    fallback = [f["auth_index"] for f in codex
                if f.get("id_token", {}).get("plan_type") == "pro"
                and f.get("priority", 0) < work["priority"]]
    return work, fallback


def usage(work):
    result = api("POST", "requests/api-call", {
        "auth_index": work["auth_index"], "method": "GET",
        "url": "https://chatgpt.com/backend-api/wham/usage",
        "header": {"Authorization": "Bearer $TOKEN$",
                   "ChatGPT-Account-Id": work["id_token"]["chatgpt_account_id"],
                   "OpenAI-Beta": "codex-1", "Originator": "Codex Desktop"}})
    if result["status_code"] != 200:
        raise RuntimeError(f"usage HTTP {result['status_code']}")
    body = json.loads(result["body"])
    if body["plan_type"] != WORK:
        raise ValueError("unexpected plan")
    return body["rate_limit"]


def recovered(limit, deadline):
    if limit["allowed"] is not True or limit["limit_reached"] is not False:
        return False
    windows = [limit["primary_window"]]
    if limit.get("secondary_window") is not None:
        windows.append(limit["secondary_window"])
    return (all(0 <= w["used_percent"] < 100 for w in windows)
            and any(w["limit_window_seconds"] == WEEK and w["reset_at"] > deadline
                    for w in windows))


def reconcile(pending, check=False):
    work, fallback = accounts()
    index = work["auth_index"]
    timers = work["cooldowns"]
    if check:
        print("Work quota available:", recovered(usage(work), time.time()))
        return
    if timers:
        if not any(t["scope"] == "credential" and t["reason"] == "credential_quota"
                   for t in timers):
            return
        # The local reset clears every model timer. Preserve unrelated failures.
        if any(t["reason"] not in ("credential_quota", "quota") for t in timers):
            return
        deadline = max(datetime.datetime.fromisoformat(t["retry_at"].replace("Z", "+00:00"))
                       .timestamp() for t in timers)
        if deadline <= time.time() or not recovered(usage(work), deadline):
            return
        current, fallback = accounts()
        if current["auth_index"] != index or signature(current) != signature(work):
            return
        pending.write_text(index)
        result = api("POST", "routing/cooldown/reset", {"auth_index": index})
        if result["status"] != "ok" or result["auth_index"] != index:
            raise RuntimeError("cooldown reset failed")
        print("Cleared stale work Codex cooldown")
    if pending.exists() and pending.read_text() == index:
        current, fallback = accounts()
        if current["auth_index"] != index or current["cooldowns"] != [] or current["unavailable"]:
            return
        for target in fallback:
            result = api("DELETE", "routing/session-affinity?" + urlencode({"auth_index": target}))
            if result["status"] != "ok" or result["auth_index"] != target:
                raise RuntimeError("affinity release failed")
            print("Released personal Codex bindings:", result["removed"])
        pending.unlink()


def signature(work):
    return sorted((t["scope"], t.get("model_key", ""), t["reason"], t["retry_at"])
                  for t in work["cooldowns"])


if __name__ == "__main__":
    try:
        reconcile(Path(os.environ["STATE_DIRECTORY"]) / "pending", "--check" in sys.argv)
    except Exception as exc:
        # Provider and management responses can contain private account details.
        print("Quota reconciliation failed:", type(exc).__name__,
              str(exc) if type(exc) is RuntimeError else "", file=sys.stderr)
        sys.exit(1)
