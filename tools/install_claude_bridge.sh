#!/bin/bash
# Installs the Claude lyric bridge (run as root, again after every change to tools/claude_bridge.py).
set -euo pipefail
group="${1:-ai}"      # the group Ten Forward runs in: only it can read the token
mkdir -p /etc/ten-forward
here=$(cd "$(dirname "$0")" && pwd)
install -d -o root -g root -m 755 /usr/local/lib/tf-claude-bridge
install -o root -g root -m 755 "$here/claude_bridge.py" /usr/local/lib/tf-claude-bridge/claude_bridge.py
if [ ! -s /etc/ten-forward/claude-bridge.token ]; then
  (umask 077; head -c 32 /dev/urandom | base64 | tr -d '/+=\n' > /etc/ten-forward/claude-bridge.token)
fi
chown "root:$group" /etc/ten-forward/claude-bridge.token; chmod 640 /etc/ten-forward/claude-bridge.token
cat > /etc/systemd/system/tf-claude-bridge.service <<'U'
[Unit]
Description=Ten Forward: Claude Sonnet lyric bridge (127.0.0.1:8461 only)
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/python3 -I /usr/local/lib/tf-claude-bridge/claude_bridge.py
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes
CapabilityBoundingSet=
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ReadWritePaths=/root
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX

[Install]
WantedBy=multi-user.target
U
systemctl daemon-reload
systemctl enable tf-claude-bridge >/dev/null 2>&1
systemctl restart tf-claude-bridge
