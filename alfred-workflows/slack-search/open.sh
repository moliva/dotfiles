#!/bin/bash
# $1 = slack:// link. With $action=login (set by the script filter) it signs in to the Slack MCP server instead.
notify() {
  local msg=${1//\"/\'}
  /usr/bin/osascript -e "display notification \"$msg\" with title \"Slack Search\""
}

if [ "$action" = "login" ]; then
  for candidate in "$HOME/.bun/bin/bun" /opt/homebrew/bin/bun /usr/local/bin/bun; do
    if [ -x "$candidate" ]; then
      bun="$candidate"
      break
    fi
  done
  if [ -z "$bun" ]; then
    notify "Bun isn't installed"
    exit 1
  fi
  notify "Finish signing in in your browser"
  if out=$("$bun" slack-mcp.ts login 2>&1); then
    notify "Signed in. Type the keyword to search Slack."
    exit 0
  fi
  notify "Sign-in failed: ${out##*$'\n'}"
  exit 1
fi

/usr/bin/open "$1"
