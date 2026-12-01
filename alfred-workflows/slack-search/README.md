# Slack Search

Jump to a Slack channel or direct message from Alfred. Enter opens it in the Slack app.

```
sl general          → #general
sl platform         → channels whose name contains "platform"
sl grace hopper     → the DM with Grace Hopper (every word must match)
sl @gh              → the DM with handle "gh"
sl                  → the first 60 conversations, alphabetically
```

| Key | Action |
| --- | --- |
| `↩` | Open in the Slack app (`slack://` link) |
| `⌘C` | Copy the web link (`app.slack.com/client/…`) |

Names that start with what you typed come first, then names with a word that starts with it, then the rest.

## Setup

No Slack app and no admin approval: the list comes from a Slack MCP server you already use, such as the one
Claude Code connects to.

1. `scripts/symlink.sh` links the workflow into Alfred and runs `build.sh`, which installs the MCP SDK with
   `bun install`. Bun is required.
2. Alfred Preferences → Workflows → Slack Search → Configure Workflow:
   - **MCP server URL**: the Slack server's URL (`claude mcp get <name>` shows it).
   - **Team ID**: the `T…` in `app.slack.com/client/T…/…` when Slack is open in a browser (open
     `<your-workspace>.slack.com` and it redirects there). On Enterprise Grid the first segment is the org's `E…`
     ID, which works the same way here. The `slack://` links need it, and the MCP server doesn't report it.
3. Type `sl` and press `↩` on **Sign in to Slack**. Your browser opens the server's sign-in page. After that
   the workflow signs in by itself.

## What it lists

- Every public channel (`#name`, with member count and topic). Private channels too, but only when the server's
  Slack app is allowed to list them. Otherwise the server answers `missing_scope` and the list is public only.
- Every person in the workspace, as a direct message. It lists people, not only the ones you have talked to, and
  skips bots.
- Not group DMs, and not which channels you have joined. The server doesn't expose either.

## How it works

`slack-mcp.ts` (Bun, using the MCP SDK) signs in to the server with OAuth and lists users and channels.
`slack_jump.py` keeps that list in Alfred's workflow cache and filters it as you type. Once the list is 6 hours
old, the next `sl` refreshes it in a background process while still showing the old list, so typing never waits.
If a refresh fails, the old list stays with a notice, and a failed refresh isn't retried for 10 minutes.

The sign-in (client registration, access and refresh tokens) is stored in
`~/Library/Application Support/Alfred/Workflow Data/com.moliva.slack-search/mcp-auth.json`, readable only by you.
Delete that file to sign out. When the server stops accepting the refresh token, the first result becomes
**Sign in to Slack again**.

## Troubleshooting

- **"Set your Slack Team ID"** or **"Set the Slack MCP server URL"**: fill both in under Configure Workflow.
- **"The workflow's dependencies aren't installed"**: run `bun install` in this folder.
- **"Couldn't load Slack: …"**: the reason comes from the sync. Run `SLACK_MCP_URL=… bun slack-mcp.ts sync` in this
  folder to see the full output (it prints the whole list as JSON when it works).
- **Sign-in never finishes**: the sign-in waits 3 minutes for the browser. Run `SLACK_MCP_URL=… bun slack-mcp.ts login`
  in a terminal to see what it reports.
- The channel and DM links use `slack://channel?team=…&id=…` and `slack://user?team=…&id=…`, which the Slack desktop
  app handles. If the app isn't installed, `⌘C` copies the web link instead.
- One server and workspace per workflow. For a second workspace, duplicate the workflow with its own URL, Team ID
  and keyword.
