#!/bin/sh
# Make the mounted data directory writable, then drop root privileges:
# agents can run Python code and MCP servers, which should not run as root.
set -e
mkdir -p /data/cache/npm /data/cache/uv /data/cache/uv-tools /data/workspaces
# Only walk the tree when ownership is wrong (caches can get large).
# (data/workspaces may have been created by Docker for the sandbox before the app started.)
# A failure here (a file vanishing meanwhile, a mount that ignores owners) must not stop the app:
# with `restart: unless-stopped` that would only be an endless restart loop.
if [ "$(stat -c %U /data)" != "studio" ] || [ "$(stat -c %U /data/cache)" != "studio" ] \
    || [ "$(stat -c %U /data/workspaces)" != "studio" ]; then
    chown -R studio:studio /data || echo "entrypoint: some files in /data could not be given to studio" >&2
fi
# Room files still held by a sandbox user (a run that was cut off, or an older sandbox): back to the app.
find /data/workspaces \( -uid +199999 -o -gid +199999 \) -exec chown -h studio:studio {} + 2>/dev/null || true
exec setpriv --reuid=studio --regid=studio --init-groups "$@"
