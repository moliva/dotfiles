#!/usr/bin/python3
"""Alfred Script Filter: open a WhatsApp chat.

The list comes straight from the WhatsApp desktop app's own databases, read-only: the chats in
ChatStorage.sqlite (newest first) and, after them, the address-book contacts in ContactsV2.sqlite
that use WhatsApp but have no chat yet. Every query word must appear in the name or the number.

A chat with a phone number opens with whatsapp://send?phone=…. Groups, and people WhatsApp only
knows by their hidden ID (…@lid, no number on this Mac), have no link, so open.sh searches for
them by name in the app instead. A query that is a phone number offers to open that number.

macOS takes almost a second to let a new process into another app's data, so the list is kept in
the workflow cache. When the databases have changed since, the cached list is shown and a
background run (WHATSAPP_CHATS_REFRESH=1) rereads them; only the very first run waits.
"""

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import unicodedata

CONTAINER = os.path.expanduser("~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared")
CHATS_DB = os.path.join(CONTAINER, "ChatStorage.sqlite")
CONTACTS_DB = os.path.join(CONTAINER, "ContactsV2.sqlite")
CACHE_DIR = os.environ.get("alfred_workflow_cache") or os.path.expanduser("~/Library/Caches/com.moliva.whatsapp-chats")
CACHE_FILE = os.path.join(CACHE_DIR, "chats.json")
# its modification time is the last background refresh, so fast typing starts only one
ATTEMPT_FILE = os.path.join(CACHE_DIR, "refresh-attempt")
RETRY_AFTER = 10

# Core Data dates count seconds from 2001-01-01
APPLE_EPOCH = 978307200
MAX_RESULTS = 50
PHONE_QUERY = re.compile(r"^\+?\d{7,15}$")
PHONE_JUNK = re.compile(r"[\s().-]")
PERSON = "@s.whatsapp.net"
HIDDEN_ID = "@lid"
GROUP = "@g.us"


def fold(text):
    """Lowercase without accents, so "jose" finds "José"."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def search_text(name):
    """The name as typed into WhatsApp's search: no emoji or symbols, which keystrokes can't type."""
    kept = "".join(c if unicodedata.category(c)[0] in "LNZ" or c in "'&-." else " " for c in name)
    return " ".join(kept.split())


def connect(path):
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


def load_contacts():
    """→ {phone digits: name}, {hidden id: phone digits} from WhatsApp's copy of the address book."""
    names, numbers = {}, {}
    try:
        db = connect(CONTACTS_DB)
        rows = db.execute(
            "SELECT ZWHATSAPPID, ZLID, ZFULLNAME, ZBUSINESSNAME FROM ZWAADDRESSBOOKCONTACT"
            " WHERE ZWHATSAPPID LIKE '%" + PERSON + "'"
        ).fetchall()
        db.close()
    except sqlite3.Error:
        return names, numbers
    for row in rows:
        phone = row["ZWHATSAPPID"].split("@")[0]
        name = (row["ZFULLNAME"] or row["ZBUSINESSNAME"] or "").strip()
        if name:
            names.setdefault(phone, name)
        if row["ZLID"]:
            numbers[row["ZLID"]] = phone
    return names, numbers


def load_chats():
    db = connect(CHATS_DB)
    rows = db.execute(
        "SELECT ZCONTACTJID, ZPARTNERNAME, ZLASTMESSAGEDATE, ZARCHIVED, ZUNREADCOUNT FROM ZWACHATSESSION"
        " WHERE ZREMOVED = 0 AND ZHIDDEN = 0 AND ZSESSIONTYPE IN (0, 1) AND ZCONTACTJID IS NOT NULL"
    ).fetchall()
    db.close()
    return rows


def entries():
    names, numbers = load_contacts()
    found = {}
    for row in load_chats():
        jid = row["ZCONTACTJID"]
        if jid.endswith(PERSON):
            phone = jid.split("@")[0]
        elif jid.endswith(HIDDEN_ID):
            phone = numbers.get(jid)
        elif jid.endswith(GROUP):
            phone = None
        else:
            continue
        name = (row["ZPARTNERNAME"] or "").strip() or names.get(phone) or ("+" + phone if phone else "")
        if not name:
            continue
        entry = {
            "jid": jid,
            "name": name,
            "phone": phone,
            "group": jid.endswith(GROUP),
            "date": row["ZLASTMESSAGEDATE"] or 0,
            "archived": bool(row["ZARCHIVED"]),
            "unread": max(row["ZUNREADCOUNT"] or 0, 0),
        }
        # one person can have two chats, one by number and one by hidden ID: keep the newer
        key = phone or jid
        if key not in found or entry["date"] > found[key]["date"]:
            found[key] = entry
    for phone, name in names.items():
        if phone not in found:
            found[phone] = {"jid": phone + PERSON, "name": name, "phone": phone, "group": False,
                            "date": None, "archived": False, "unread": 0}
    return list(found.values())


def stamp():
    """The databases' modification times, which stat reads without the slow access check."""
    times = []
    for path in (CHATS_DB, CHATS_DB + "-wal", CONTACTS_DB, CONTACTS_DB + "-wal"):
        try:
            times.append(os.stat(path).st_mtime)
        except OSError:
            times.append(None)
    return times


def load_cache():
    try:
        with open(CACHE_FILE) as f:
            cache = json.load(f)
        return cache if isinstance(cache.get("entries"), list) else None
    except (OSError, ValueError, AttributeError):
        return None


def refresh():
    """Rereads the databases into the cache. → the entries; raises sqlite3.Error."""
    current = stamp()
    found = entries()
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = CACHE_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"stamp": current, "entries": found}, f)
        os.replace(tmp, CACHE_FILE)
    except OSError:
        pass
    return found


def start_background_refresh():
    try:
        if time.time() - os.path.getmtime(ATTEMPT_FILE) < RETRY_AFTER:
            return
    except OSError:
        pass
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(ATTEMPT_FILE, "a"):
            pass
        os.utime(ATTEMPT_FILE)
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__)],
            env=dict(os.environ, WHATSAPP_CHATS_REFRESH="1"),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


def ago(date):
    seconds = time.time() - (date + APPLE_EPOCH)
    if seconds < 3600:
        return "%d min ago" % max(1, seconds // 60)
    if seconds < 86400:
        return "%d h ago" % (seconds // 3600)
    if seconds < 60 * 86400:
        return "%d d ago" % (seconds // 86400)
    return time.strftime("%b %Y", time.localtime(date + APPLE_EPOCH))


def rank(words, name):
    """0 when the name starts with the first query word, 1 when a word in it does, else 2."""
    if not words:
        return 0
    text = fold(name)
    if text.startswith(words[0]):
        return 0
    return 1 if any(part.startswith(words[0]) for part in text.split()) else 2


def item(entry):
    phone = entry["phone"]
    kind = "Group" if entry["group"] else ("+" + phone if phone else "Not in your contacts")
    parts = [kind]
    if entry["date"] is None:
        parts.append("no chat yet")
    elif entry["date"]:
        parts.append(ago(entry["date"]))
    if entry["unread"]:
        parts.append("%d unread" % entry["unread"])
    if entry["archived"]:
        parts.append("archived")
    if not phone:
        parts.append("↩ searches for it in WhatsApp")
    return {
        "uid": entry["jid"],
        "title": entry["name"],
        "subtitle": " · ".join(parts),
        "arg": phone or entry["name"],
        "autocomplete": entry["name"],
        "valid": True,
        "variables": {"phone": phone or "", "search": search_text(entry["name"])},
        "text": {"copy": "+" + phone if phone else entry["name"], "largetype": entry["name"]},
    }


def note(title, subtitle=""):
    return {"title": title, "subtitle": subtitle, "valid": False}


def emit(items):
    json.dump({"items": items}, sys.stdout)
    sys.stdout.write("\n")


def main():
    if os.environ.get("WHATSAPP_CHATS_REFRESH"):
        try:
            refresh()
        except sqlite3.Error:
            pass
        return

    query = sys.argv[1] if len(sys.argv) > 1 else ""
    top = []
    number = PHONE_JUNK.sub("", query)
    if PHONE_QUERY.match(number):
        digits = number.lstrip("+")
        top.append({
            "uid": "number",
            "title": "Open a chat with +" + digits,
            "subtitle": "Country code first, as in +44 7700 900123",
            "arg": digits,
            "valid": True,
            "variables": {"phone": digits, "search": ""},
            "text": {"copy": "+" + digits},
        })

    if not os.path.isdir(CONTAINER):
        return emit(top or [note("WhatsApp isn't set up on this Mac", "Install WhatsApp from the App Store and link it to your phone")])
    cache = load_cache()
    try:
        if cache is None:
            everything = refresh()
        else:
            everything = cache["entries"]
            if cache.get("stamp") != stamp():
                start_background_refresh()
    except sqlite3.Error as e:
        return emit(top + [note(
            "Couldn't read WhatsApp's chat list (%s)" % e,
            "If macOS asked whether Alfred may access data from other apps, allow it in System Settings → Privacy & Security",
        )])

    words = [w for w in fold(query).split() if w]
    matched = []
    for entry in everything:
        haystack = fold(entry["name"]) + " " + (entry["phone"] or "")
        if all(w in haystack for w in words):
            newest = -(entry["date"] if entry["date"] is not None else -1)
            matched.append(((rank(words, entry["name"]), newest, fold(entry["name"])), entry))
    matched.sort(key=lambda pair: pair[0])
    rows = [item(entry) for _, entry in matched[:MAX_RESULTS]]
    if not rows and not top:
        rows.append(note("No chats match “%s”" % query if query.strip() else "No chats found"))
    emit(top + rows)


if __name__ == "__main__":
    main()
