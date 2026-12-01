#!/bin/sh
# Install the workflow's dependencies (the MCP SDK) from the lockfile. scripts/symlink.sh runs this.
set -e
cd "$(dirname "$0")"
bun install --frozen-lockfile
