#!/bin/sh
set -e

mkdir -p /data/characters /data/personas /data/themes /data/thumbs

# Ensure the data directory (which may be a host-mounted volume owned by root)
# is writable by the nanook user before dropping privileges.
chown -R nanook:nanook /data

exec gosu nanook "$@"
