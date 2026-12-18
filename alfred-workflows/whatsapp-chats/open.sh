#!/bin/bash
# Opens the chat the script filter picked. $phone (digits, country code first) opens through
# WhatsApp's link; without one (groups, people known only by a hidden ID) it types $search into
# the app's chat search and opens the first result, which needs Accessibility access for Alfred.

if [ -n "$phone" ]; then
  exec /usr/bin/open "whatsapp://send?phone=$phone"
fi

[ -n "$search" ] || exit 0

/usr/bin/osascript - "$search" <<'APPLESCRIPT'
on run argv
  set chatName to item 1 of argv
  tell application "WhatsApp" to activate
  tell application "System Events"
    repeat 40 times
      if exists (process "WhatsApp") then
        if frontmost of process "WhatsApp" then exit repeat
      end if
      delay 0.1
    end repeat
    delay 0.2
    keystroke "f" using command down
    delay 0.3
    keystroke "a" using command down
    keystroke chatName
    delay 0.8
    key code 125
    delay 0.1
    key code 36
  end tell
end run
APPLESCRIPT
