# WhatsApp Chats

Open a WhatsApp chat from Alfred. Enter opens it in the WhatsApp desktop app.

```
wa ana                → chats and contacts whose name contains "ana", newest chat first
wa team lunch         → every word must match; accents don't matter ("jose" finds "José")
wa 7700               → people whose number contains 7700
wa +44 7700 900123    → open a chat with that number, even with no chat yet
wa                    → your most recent chats
```

| Key | Action |
| --- | --- |
| `↩` | Open the chat in WhatsApp |
| `⌘C` | Copy the number (`+…`), or the name for a group |

Names that start with what you typed come first, then names with a word that starts with it, then the rest.
Within each, the newest chat comes first, and contacts you have never chatted with come last.

## Setup

1. Install WhatsApp for Mac (the App Store app) and link it to your phone.
2. `scripts/symlink.sh` links the workflow into Alfred. There is nothing to build: it runs on the system
   `/usr/bin/python3`.
3. Give Alfred **Full Disk Access** (System Settings → Privacy & Security → Full Disk Access → add
   Alfred). Without it, macOS asks "Alfred would like to access data from other apps" again and again, and
   the list can't refresh in the background while that dialog is open.
4. For groups (see below), Alfred needs Accessibility access: System Settings → Privacy & Security →
   Accessibility.

## What it lists

- Every chat in the app's chat list, groups included, except removed and locked (hidden) chats.
- The contacts from your address book who use WhatsApp, even with no chat yet.
- A person with two chats (one by number, one by hidden ID) shows once.

## How it opens a chat

- **People with a number**: `whatsapp://send?phone=<number>`, which the app handles directly.
- **Groups, and people with no number on this Mac**: WhatsApp's link only takes a phone number, and newer chats
  can use a hidden ID (`…@lid`) instead of the number when the person isn't in your address book. For those,
  `open.sh` brings WhatsApp to the front, presses `⌘F`, types the name and opens the first result. Emoji in
  the name are left out, because keystrokes can't type them. The subtitle says "↩ searches for it in WhatsApp".

## How it works

`whatsapp_chats.py` reads two databases in
`~/Library/Group Containers/group.net.whatsapp.WhatsApp.shared/`, read-only:

- `ChatStorage.sqlite`, table `ZWACHATSESSION`: chats, names, last message time, unread count, archived.
- `ContactsV2.sqlite`, table `ZWAADDRESSBOOKCONTACT`: contact names, numbers, and which hidden ID belongs to
  which number.

macOS takes almost a second to let each new process into another app's data, so the list is kept in Alfred's
workflow cache (`chats.json`). When the databases' modification times change, the cached list is shown and a
background run rereads them, so typing never waits; only the very first `wa` does. Nothing leaves the Mac. The databases are WhatsApp's internal format, so an app update
can rename things; the workflow then shows "Couldn't read WhatsApp's chat list" with the reason.

## Troubleshooting

- **"Couldn't read WhatsApp's chat list (unable to open database file)"**, or `wa` hangs on its first run:
  Alfred isn't allowed to read other apps' data. Give it Full Disk Access.
- **A new chat is missing**: the list refreshes in the background after WhatsApp writes to its database, so
  type the keyword again. Deleting the workflow's cache folder forces a full reread.
- **A group opens the wrong chat, or nothing**: the app took longer than expected to show the search results.
  Raise the `delay 0.8` in `open.sh`.
