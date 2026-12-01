#!/usr/bin/python3
"""Alfred Script Filter: jump to a Slack channel or direct message.

The channels and people come from a Slack MCP server. slack-mcp.ts (Bun) signs in to it once
through the browser and lists everything; this script keeps that list in the workflow cache,
keeps the results whose name matches every query word (a leading # or @ is ignored) and emits
slack:// links, which the Slack desktop app opens. ⌘C copies the web link instead.

The list is refreshed in the background once it is SYNC_AFTER seconds old, so typing never waits
for the server, except on the very first run. A failed refresh keeps the old list and shows a
notice. When the sign-in is missing or has expired, the first result signs in again.

SLACK_MCP_URL is the MCP server URL and SLACK_TEAM the workspace's Team ID (T…), which the
slack:// links need. SLACK_JUMP_REFRESH=1 runs one refresh and exits, which is how the
background refresh calls this script.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SYNC_SCRIPT = os.path.join(HERE, "slack-mcp.ts")
CACHE_DIR = os.environ.get("alfred_workflow_cache") or os.path.expanduser(
    "~/Library/Caches/com.moliva.slack-search"
)
DATA_DIR = os.environ.get("alfred_workflow_data") or os.path.expanduser(
    "~/Library/Application Support/Alfred/Workflow Data/com.moliva.slack-search"
)
AUTH_FILE = os.path.join(DATA_DIR, "mcp-auth.json")
DIRECTORY_FILE = os.path.join(CACHE_DIR, "directory.json")
# its modification time is the last attempt, which keeps keystrokes from starting several syncs
ATTEMPT_FILE = os.path.join(CACHE_DIR, "sync-attempt")

SYNC_AFTER = 6 * 3600
RETRY_AFTER = 10 * 60
SYNC_TIMEOUT = 50
MAX_RESULTS = 60
TOPIC_MAX = 80
BUN_PATHS = ("~/.bun/bin/bun", "/opt/homebrew/bin/bun", "/usr/local/bin/bun")
# T… is a workspace; Enterprise Grid orgs use E… in the web client's URLs
TEAM_RE = re.compile(r"^[TE][A-Z0-9]{6,}$")


def find_bun():
    for path in BUN_PATHS:
        path = os.path.expanduser(path)
        if os.access(path, os.X_OK):
            return path
    return shutil.which("bun")


def signed_in():
    try:
        with open(AUTH_FILE) as f:
            return bool((json.load(f).get("tokens") or {}).get("access_token"))
    except (OSError, ValueError, AttributeError):
        return False


def load_directory():
    try:
        with open(DIRECTORY_FILE) as f:
            directory = json.load(f)
    except (OSError, ValueError):
        return None
    ok = isinstance(directory, dict) and isinstance(directory.get("users"), list) and isinstance(directory.get("channels"), list)
    return directory if ok and isinstance(directory.get("fetched_at"), (int, float)) else None


def save_directory(directory):
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = DIRECTORY_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(directory, f)
        os.replace(tmp, DIRECTORY_FILE)
    except OSError:
        pass


def touch_attempt():
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(ATTEMPT_FILE, "a"):
            pass
        os.utime(ATTEMPT_FILE)
    except OSError:
        pass


def recently_attempted():
    try:
        return time.time() - os.path.getmtime(ATTEMPT_FILE) < RETRY_AFTER
    except OSError:
        return False


def run_sync(bun):
    """Runs the sync. → (directory, None) or (None, (code, message)), code being "login" or "failed"."""
    try:
        done = subprocess.run(
            [bun, SYNC_SCRIPT, "sync"], capture_output=True, text=True, timeout=SYNC_TIMEOUT, cwd=HERE
        )
    except subprocess.TimeoutExpired:
        return None, ("failed", "the Slack MCP server took too long")
    except OSError as e:
        return None, ("failed", "couldn't run Bun (%s)" % (e.strerror or e))
    if done.returncode == 2:
        return None, ("login", "sign-in needed")
    if done.returncode != 0:
        lines = done.stderr.strip().splitlines()
        return None, ("failed", lines[-1] if lines else "the sync failed")
    try:
        directory = json.loads(done.stdout)
        if not isinstance(directory["users"], list) or not isinstance(directory["channels"], list):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return None, ("failed", "the sync returned something unexpected")
    return directory, None


def refresh(bun):
    """Syncs and saves the list. → None, or the error (code, message) when the old list is kept."""
    touch_attempt()
    directory, error = run_sync(bun)
    if directory is not None:
        directory["fetched_at"] = time.time()
        directory["error"] = None
        save_directory(directory)
        return None
    previous = load_directory()
    if previous is not None:
        previous["error"] = {"code": error[0], "message": error[1]}
        save_directory(previous)
    return error


def start_background_refresh():
    touch_attempt()
    try:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__)],
            env=dict(os.environ, SLACK_JUMP_REFRESH="1"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def ago(seconds):
    if seconds < 3600:
        return "%d min" % max(1, seconds // 60)
    if seconds < 86400:
        return "%d h" % (seconds // 3600)
    return "%d d" % (seconds // 86400)


def note(title, subtitle=""):
    return {"title": title, "subtitle": subtitle, "valid": False}


def login_item(title, subtitle):
    # the workflow's script action signs in when $action is "login", instead of opening a link
    return {"title": title, "subtitle": subtitle, "arg": "login", "valid": True, "variables": {"action": "login"}}


SLACK_LINK = re.compile(r"<([^>|]+)(?:\|([^>]*))?>")
EMOJI_CODE = re.compile(r":[a-z0-9_+'-]+:")


def plain(text):
    """Slack markup as one line of plain text: <url|label> → label, :emoji: codes dropped."""
    text = SLACK_LINK.sub(lambda m: m.group(2) or m.group(1), text)
    return " ".join(EMOJI_CODE.sub(" ", text).split())


def clip(text, limit):
    return text if len(text) <= limit else text[:limit] + "…"


def rank(words, search):
    """0 when the name starts with the first query word, 1 when a part of it does, else 2."""
    if not words:
        return 0
    text = search.lower()
    if text.startswith(words[0]):
        return 0
    return 1 if any(p.startswith(words[0]) for p in re.split(r"[\s_.-]+", text)) else 2


def results(directory, team, query):
    words = [w for w in (w.lstrip("#@").lower() for w in query.split()) if w]
    found = []

    def add(uid, title, subtitle, search, arg, web):
        if not all(w in search.lower() for w in words):
            return
        found.append(((rank(words, search), title.lower()), {
            "uid": uid,
            "title": title,
            "subtitle": subtitle,
            "arg": arg,
            "autocomplete": title,
            "valid": True,
            "text": {"copy": web},
        }))

    for user in directory["users"]:
        uid = user.get("id")
        if not uid or user.get("is_bot"):
            continue
        handle = user.get("name") or ""
        real = user.get("real_name") or ""
        title = user.get("display_name") or real or handle or uid
        subtitle = " · ".join(filter(None, ["Direct message", "@" + handle if handle else "", user.get("title") or ""]))
        add(
            uid, title, subtitle, " ".join([title, real, handle]),
            "slack://user?team=%s&id=%s" % (team, uid),
            "https://app.slack.com/client/%s/%s" % (team, uid),
        )

    for channel in directory["channels"]:
        cid = channel.get("id")
        name = channel.get("name")
        if not cid or not name or channel.get("is_archived"):
            continue
        members = channel.get("num_members")
        about = plain(channel.get("topic") or "") or plain(channel.get("purpose") or "")
        subtitle = " · ".join(filter(None, [
            "Private channel" if channel.get("is_private") else "Channel",
            "%d members" % members if members else "",
            clip(about, TOPIC_MAX),
        ]))
        add(
            cid, "#" + name, subtitle, name,
            "slack://channel?team=%s&id=%s" % (team, cid),
            "https://app.slack.com/client/%s/%s" % (team, cid),
        )

    found.sort(key=lambda pair: pair[0])
    return [item for _, item in found[:MAX_RESULTS]]


def emit(items):
    json.dump({"items": items}, sys.stdout)
    sys.stdout.write("\n")


def main():
    bun = find_bun()
    if os.environ.get("SLACK_JUMP_REFRESH"):
        if bun and signed_in():
            refresh(bun)
        return

    query = sys.argv[1] if len(sys.argv) > 1 else ""
    url = os.environ.get("SLACK_MCP_URL", "").strip()
    team = os.environ.get("SLACK_TEAM", "").strip()
    setup = []
    if not url:
        setup.append(note("Set the Slack MCP server URL", "Configure Workflow → MCP server URL"))
    if not TEAM_RE.match(team):
        setup.append(note(
            "Set your Slack Team ID" if not team else "That Slack Team ID doesn't look right",
            "Configure Workflow → Team ID. It's the T… (or E…) in app.slack.com/client/T…/… when Slack is open in a browser",
        ))
    if setup:
        return emit(setup)
    if bun is None:
        return emit([note("Bun isn't installed", "Install it (brew install bun), then type again")])
    if not os.path.isdir(os.path.join(HERE, "node_modules")):
        return emit([note("The workflow's dependencies aren't installed", "Run bun install in the workflow folder")])

    notices = []
    directory = load_directory()
    if directory is None:
        if not signed_in():
            return emit([login_item("Sign in to Slack", "↩ opens your browser to sign in to the Slack MCP server, once")])
        error = refresh(bun)
        directory = load_directory()
        if directory is None:
            if error and error[0] == "login":
                return emit([login_item("Sign in to Slack again", "The sign-in expired. ↩ opens your browser")])
            return emit([note("Couldn't load Slack: " + (error[1] if error else "no data"), "Check the server URL and your connection, then type again")])
    else:
        failure = directory.get("error") or {}
        if not signed_in() or failure.get("code") == "login":
            notices.append(login_item("Sign in to Slack again", "The sign-in expired. ↩ opens your browser"))
        elif failure:
            notices.append(note(
                "Couldn't refresh the Slack list: " + str(failure.get("message", "unknown error")),
                "Showing the list from %s ago" % ago(int(time.time() - directory["fetched_at"])),
            ))
        stale = time.time() - directory["fetched_at"] > SYNC_AFTER
        if stale and signed_in() and not recently_attempted():
            start_background_refresh()

    rows = results(directory, team, query)
    if not rows:
        notices.append(note("No conversations match “%s”" % query if query.strip() else "No conversations found"))
    emit(notices + rows)


if __name__ == "__main__":
    main()
