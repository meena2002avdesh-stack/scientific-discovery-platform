#!/usr/bin/env python3
"""Supabase cloud workspace for the Unified AI Scientific Discovery Platform.

Optional sign-in + cloud My Workspace, so the same workspace can appear on
phone and laptop. Standard library only (urllib REST calls):

- Auth:  POST /auth/v1/signup, POST /auth/v1/token?grant_type=password,
         POST /auth/v1/logout, POST /auth/v1/recover (password reset email)
- Data:  PostgREST /rest/v1/<table> with the user's access token; Row Level
         Security in supabase_schema.sql limits every user to their own rows
         (auth.uid() = user_id).

Configuration comes ONLY from the environment variables SUPABASE_URL and
SUPABASE_ANON_KEY (on Streamlit Cloud these are set through Streamlit
Secrets and copied into the process environment by app.py; on a laptop set
them in the terminal). The anon/public key is designed to be used with RLS.
The service_role key and the database password must NEVER be used here, in
GitHub, or in chat.

Honest fallback: if the environment variables are missing, is_configured()
is False, status() says so plainly, and every cloud call raises
CloudNotConfigured. The local workspace (workspace_feature.py) keeps working
unchanged; nothing claims cloud storage that does not exist.

Security notes: passwords are sent once over HTTPS to Supabase Auth and are
never stored, logged, or returned by this module. Session tokens are kept
only in the caller's in-memory session dict. Error messages never include
the password or token. Saving to cloud never upgrades a confidence label;
workspace tests are personal records, not official test-log/Failure Memory
records.
"""
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

TABLES = ("profiles", "workspace_problems", "workspace_evidence",
          "workspace_tests")
VERDICTS = ("PASS", "FAIL", "INCONCLUSIVE")
CONFIDENCE = ("Verified", "Partial", "Hypothesis", "Unverified")
MIN_PASSWORD_LENGTH = 10
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

_config = {"url": None, "anon_key": None, "loaded": False}
_transport = None  # injectable for tests: fn(method, url, headers, body)->(status, dict)


class CloudError(Exception):
    """A cloud call failed; message is safe to show (no secrets inside)."""


class CloudNotConfigured(CloudError):
    """SUPABASE_URL / SUPABASE_ANON_KEY missing: local workspace only."""


def _clean_config_value(value):
    """Trim whitespace and accidental surrounding quotes from config."""
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        value = value[1:-1].strip()
    return value


def configure(url=None, anon_key=None):
    """Set config in memory (app.py passes Streamlit Secrets values here).

    Environment variables remain the source of truth when arguments are
    None. Returns True when both values are present. Never returns the key.
    """
    _config["url"] = _clean_config_value(
        url or os.environ.get("SUPABASE_URL")).rstrip("/") or None
    _config["anon_key"] = _clean_config_value(
        anon_key or os.environ.get("SUPABASE_ANON_KEY")) or None
    _config["loaded"] = True
    return bool(_config["url"] and _config["anon_key"])


def is_configured():
    if not _config["loaded"]:
        configure()
    return bool(_config["url"] and _config["anon_key"])


def status():
    """Honest status line; never includes the key."""
    if is_configured():
        return {"configured": True,
                "label": "Cloud workspace configured (Supabase). Sign in to "
                         "see the same My Workspace on phone and laptop."}
    return {"configured": False,
            "label": "Cloud workspace not configured yet — local workspace "
                     "only on this computer/browser. Set SUPABASE_URL and "
                     "SUPABASE_ANON_KEY (Streamlit Secrets on Cloud) to "
                     "enable sign-in."}


def set_transport(fn):
    """Test hook: replace the HTTP transport. Pass None to restore."""
    global _transport
    _transport = fn


def _require_config():
    if not is_configured():
        raise CloudNotConfigured(status()["label"])


def _validate_email(email):
    email = (email or "").strip()
    if not _EMAIL_RE.match(email):
        raise CloudError("Enter a valid email address.")
    return email


def _http(method, path, body=None, access_token=None, extra_headers=None):
    _require_config()
    url = _config["url"] + path
    headers = {"apikey": _config["anon_key"],
               "Content-Type": "application/json"}
    if access_token:
        # A signed-in user's JWT is the only Bearer token sent with a new
        # sb_publishable_ key; that key itself belongs only in `apikey`.
        headers["Authorization"] = "Bearer " + access_token
    elif not _config["anon_key"].startswith("sb_publishable_"):
        # Legacy anon keys are JWTs and Supabase also accepts/expects them
        # as the anonymous Bearer token on unauthenticated Auth calls.
        headers["Authorization"] = "Bearer " + _config["anon_key"]
    if extra_headers:
        headers.update(extra_headers)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    if _transport is not None:
        code, data = _transport(method, url, headers, payload)
    else:
        req = urllib.request.Request(url, data=payload, headers=headers,
                                     method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                code = resp.status
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            code = exc.code
            raw = exc.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as exc:
            raise CloudError(
                "Could not reach the cloud workspace service. Check the "
                "internet connection and SUPABASE_URL, then try again. "
                f"({type(exc).__name__})")
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}
    if code >= 400:
        msg = ""
        if isinstance(data, dict):
            msg = (data.get("msg") or data.get("message")
                   or data.get("error_description") or data.get("error") or "")
        # Same message for wrong password and unknown email (no account leak).
        if "invalid login credentials" in str(msg).lower():
            msg = "Email or password is incorrect."
        raise CloudError(f"Cloud request failed ({code}): "
                         f"{msg or 'no detail returned'}")
    return data


def _session_from(data, email):
    user = data.get("user") or {}
    return {"access_token": data.get("access_token", ""),
            "refresh_token": data.get("refresh_token", ""),
            "user_id": user.get("id", ""),
            "email": user.get("email", email),
            "email_confirmed": bool(user.get("email_confirmed_at")
                                    or user.get("confirmed_at"))}


# --------------------------------------------------------------------- auth
def sign_up(email, password):
    """Create account. Returns session dict, or {'needs_email_confirmation': True}.

    Supabase may require email confirmation before the first sign-in; that
    state is reported honestly instead of pretending the user is signed in.
    """
    email = _validate_email(email)
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise CloudError(f"Password must be at least {MIN_PASSWORD_LENGTH} "
                         "characters. Use a strong password you do not "
                         "reuse elsewhere.")
    data = _http("POST", "/auth/v1/signup",
                 {"email": email, "password": password})
    if data.get("access_token"):
        return _session_from(data, email)
    return {"needs_email_confirmation": True, "email": email,
            "message": "Account created. Open the confirmation email from "
                       "Supabase, confirm your email, then sign in here."}


def sign_in(email, password):
    email = _validate_email(email)
    if not password:
        raise CloudError("Enter your password.")
    data = _http("POST", "/auth/v1/token?grant_type=password",
                 {"email": email, "password": password})
    session = _session_from(data, email)
    if not session["access_token"] or not session["user_id"]:
        raise CloudError("Sign-in did not return a session. Try again.")
    return session


def sign_out(session):
    """Best-effort server sign-out; local session is dropped by the caller."""
    token = (session or {}).get("access_token")
    if token and is_configured():
        try:
            _http("POST", "/auth/v1/logout", {}, access_token=token)
        except CloudError:
            pass  # token expires on its own; never block sign-out locally
    return True


def request_password_reset(email):
    """Ask Supabase to email a password-reset link to the user."""
    email = _validate_email(email)
    _http("POST", "/auth/v1/recover", {"email": email})
    return ("If an account exists for this email, Supabase will send a "
            "password-reset link. Open it and set a new strong password.")


def refresh_session(session):
    token = (session or {}).get("refresh_token")
    if not token:
        raise CloudError("No refresh token; sign in again.")
    data = _http("POST", "/auth/v1/token?grant_type=refresh_token",
                 {"refresh_token": token})
    return _session_from(data, (session or {}).get("email", ""))


# --------------------------------------------------------------------- data
def _require_session(session):
    if not session or not session.get("access_token") \
            or not session.get("user_id"):
        raise CloudError("Sign in first to use the cloud workspace.")
    return session


def _list(session, table, order="created_at.desc", limit=100):
    _require_session(session)
    q = urllib.parse.urlencode({"select": "*", "order": order,
                                "limit": str(limit)})
    data = _http("GET", f"/rest/v1/{table}?{q}",
                 access_token=session["access_token"])
    return data if isinstance(data, list) else []


def _insert(session, table, row, upsert_local=False):
    _require_session(session)
    row = dict(row)
    row["user_id"] = session["user_id"]  # RLS also enforces this server-side
    path = f"/rest/v1/{table}"
    headers = {"Prefer": "return=representation"}
    if upsert_local and row.get("local_id"):
        path += "?on_conflict=user_id,local_id"
        headers["Prefer"] = ("return=representation,"
                             "resolution=ignore-duplicates")
    data = _http("POST", path, row, access_token=session["access_token"],
                 extra_headers=headers)
    if isinstance(data, list):
        return data[0] if data else {"already_imported": True}
    return data


def _update(session, table, row_id, changes):
    _require_session(session)
    changes = {k: v for k, v in dict(changes).items() if k != "user_id"}
    q = urllib.parse.urlencode({"id": f"eq.{row_id}"})
    data = _http("PATCH", f"/rest/v1/{table}?{q}", changes,
                 access_token=session["access_token"],
                 extra_headers={"Prefer": "return=representation"})
    if isinstance(data, list):
        return data[0] if data else None
    return data


def _delete(session, table, row_id):
    _require_session(session)
    q = urllib.parse.urlencode({"id": f"eq.{row_id}"})
    _http("DELETE", f"/rest/v1/{table}?{q}",
          access_token=session["access_token"],
          extra_headers={"Prefer": "return=representation"})
    return True


def upsert_profile(session, display_name):
    _require_session(session)
    row = {"user_id": session["user_id"],
           "display_name": (display_name or "").strip()[:80] or None}
    data = _http("POST", "/rest/v1/profiles?on_conflict=user_id", row,
                 access_token=session["access_token"],
                 extra_headers={"Prefer": "return=representation,"
                                          "resolution=merge-duplicates"})
    return data[0] if isinstance(data, list) and data else data


def list_problems(session):
    return _list(session, "workspace_problems")


def add_problem(session, title, description="", local_id=None,
                confidence="Hypothesis"):
    title = (title or "").strip()
    if not title:
        raise CloudError("Write a problem title first.")
    if confidence not in CONFIDENCE:
        confidence = "Hypothesis"
    return _insert(session, "workspace_problems",
                   {"title": title[:200],
                    "description": (description or "").strip()[:2000] or None,
                    "confidence": confidence, "local_id": local_id},
                   upsert_local=bool(local_id))


def update_problem(session, row_id, title=None, description=None):
    changes = {}
    if title is not None:
        changes["title"] = title.strip()[:200]
    if description is not None:
        changes["description"] = description.strip()[:2000] or None
    return _update(session, "workspace_problems", row_id, changes)


def delete_problem(session, row_id):
    return _delete(session, "workspace_problems", row_id)


def list_evidence(session):
    return _list(session, "workspace_evidence")


def add_evidence(session, entry, local_id=None):
    """Save one evidence entry (same shape as workspace_feature entries)."""
    return _insert(session, "workspace_evidence", {
        "local_id": local_id or entry.get("id"),
        "title": entry.get("title") or entry.get("file_name"),
        "file_name": entry.get("file_name") or entry.get("title"),
        "sha256": entry.get("sha256") or None,
        "summary": entry.get("summary") or None,
        "notes": entry.get("notes") or [],
        "dois": entry.get("dois") or [],
        "gap_signals": entry.get("gap_signals") or [],
        "left_out": entry.get("left_out") or None,
        "confidence": entry.get("confidence")
        if entry.get("confidence") in CONFIDENCE else "Partial",
    }, upsert_local=True)


def delete_evidence(session, row_id):
    return _delete(session, "workspace_evidence", row_id)


def list_tests(session):
    return _list(session, "workspace_tests", order="recorded_at.desc")


def add_test(session, entry, local_id=None):
    """Save one personal test record. Locked criteria + verdict required.

    This is a personal workspace record only; it is never written to the
    official test log or Failure Memory.
    """
    problem = (entry.get("problem") or "").strip()
    hypothesis = (entry.get("hypothesis") or "").strip()
    criteria = (entry.get("locked_criteria") or "").strip()
    verdict = (entry.get("verdict") or "").strip().upper()
    if not problem or not hypothesis or not criteria:
        raise CloudError("Problem, hypothesis and locked criteria are all "
                         "required. No valid reason, no verdict.")
    if verdict not in VERDICTS:
        raise CloudError("Verdict must be PASS, FAIL or INCONCLUSIVE.")
    return _insert(session, "workspace_tests", {
        "local_id": local_id or entry.get("id"),
        "problem": problem[:200], "hypothesis": hypothesis[:2000],
        "locked_criteria": criteria[:2000],
        "criteria_fingerprint": entry.get("criteria_fingerprint") or None,
        "dataset_name": entry.get("dataset_name") or None,
        "dataset_sha256": entry.get("dataset_sha256") or None,
        "verdict": verdict,
        "result_summary": (entry.get("result_summary") or "").strip()[:2000] or None,
        "confidence": entry.get("confidence")
        if entry.get("confidence") in CONFIDENCE else "Partial",
    }, upsert_local=True)


def delete_test(session, row_id):
    return _delete(session, "workspace_tests", row_id)


def import_local_workspace(session, local_data):
    """Import this device's local workspace into the signed-in account.

    Explicit, user-triggered only. Idempotent by (user_id, local_id):
    importing twice adds 0 duplicates (server ignores conflicts). Counts
    are returned for honest display; the local copy is never deleted here.
    """
    _require_session(session)
    counts = {"problems": 0, "evidence": 0, "tests": 0, "skipped": 0}
    if local_data.get("user_name"):
        upsert_profile(session, local_data["user_name"])
    for p in local_data.get("problems", []):
        try:
            add_problem(session, p.get("title", ""), p.get("description", ""),
                        local_id=p.get("id"),
                        confidence=p.get("confidence", "Hypothesis"))
            counts["problems"] += 1
        except CloudError:
            counts["skipped"] += 1
    for e in local_data.get("evidence", []):
        try:
            add_evidence(session, e)
            counts["evidence"] += 1
        except CloudError:
            counts["skipped"] += 1
    for t in local_data.get("tests", []):
        try:
            add_test(session, t)
            counts["tests"] += 1
        except CloudError:
            counts["skipped"] += 1
    counts["note"] = ("Import sent to your cloud account. Re-importing "
                      "adds 0 duplicates. Your local copy is unchanged.")
    return counts
