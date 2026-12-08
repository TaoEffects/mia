#!/bin/bash
# Persistent, reversible zram writeback setup for PS5 Linux (kernel >= 7.x).
# Uses a preallocated 2 GiB backing file on the secondary SSD (/jeux/.zram-backing on /dev/sdb4)
# so zram writeback NEVER contends with Qwen4 per_layer_token_embd mmap reads on /dev/sda1.
# Never reformats any partition; never runs swapoff on the live system; fail-safe if /jeux is absent.
set -euo pipefail

BACKING="/jeux/.zram-backing"
SIZE_MB=2048

if ! mountpoint -q /jeux; then
  echo "ERROR: /jeux (/dev/sdb4) is not mounted; aborting safely." >&2
  exit 1
fi

echo "[1/4] Creating ${SIZE_MB} MiB contiguous backing file at ${BACKING} on /dev/sdb4..."
if [ ! -f "$BACKING" ]; then
  sudo fallocate -l "${SIZE_MB}M" "$BACKING"
  sudo chmod 600 "$BACKING"
fi

echo "[2/4] Installing boot-time zram backing_dev hook (/usr/local/bin/ps5-zram-setup)..."
sudo tee /usr/local/bin/ps5-zram-setup >/dev/null <<'EOF'
#!/bin/bash
set -euo pipefail
BACKING="/jeux/.zram-backing"
# Fail-safe: if secondary SSD /jeux is detached, boot zram0 normally without writeback
[ -f "$BACKING" ] || exit 0
if [ -r /sys/block/zram0/backing_dev ] && [ "$(cat /sys/block/zram0/backing_dev)" = "none" ]; then
  if ! swapon --show=NAME --noheadings | grep -qx "/dev/zram0"; then
    LOOP=$(losetup --find --show "$BACKING")
    echo "$LOOP" > /sys/block/zram0/backing_dev
    echo 1 > /sys/block/zram0/writeback_limit_enable 2>/dev/null || true
    # Cap writeback budget to 2 GiB (524288 4KiB pages) per boot cycle to protect SSD endurance
    echo 524288 > /sys/block/zram0/writeback_limit 2>/dev/null || true
  fi
fi
EOF
sudo chmod 755 /usr/local/bin/ps5-zram-setup

echo "[3/4] Installing periodic huge+idle writeback script (/usr/local/bin/ps5-zram-writeback)..."
sudo tee /usr/local/bin/ps5-zram-writeback >/dev/null <<'EOF'
#!/bin/bash
set -euo pipefail
[ -r /sys/block/zram0/backing_dev ] || exit 0
[ "$(cat /sys/block/zram0/backing_dev)" != "none" ] || exit 0
# 1) Write back incompressible (huge) pages immediately (0% compression gain in RAM)
echo huge > /sys/block/zram0/writeback 2>/dev/null || true
# 2) Write back pages that stayed idle since the previous run, then mark remaining pages idle for next run
echo idle > /sys/block/zram0/writeback 2>/dev/null || true
echo all  > /sys/block/zram0/idle 2>/dev/null || true
EOF
sudo chmod 755 /usr/local/bin/ps5-zram-writeback

echo "[4/4] Installing systemd drop-in for systemd-zram-setup@zram0.service + writeback timer..."
sudo mkdir -p /etc/systemd/system/systemd-zram-setup@zram0.service.d
sudo tee /etc/systemd/system/systemd-zram-setup@zram0.service.d/writeback.conf >/dev/null <<'EOF'
[Unit]
After=jeux.mount
Wants=jeux.mount

[Service]
ExecStartPre=/usr/local/bin/ps5-zram-setup
EOF

sudo tee /etc/systemd/system/ps5-zram-writeback.service >/dev/null <<'EOF'
[Unit]
Description=Write back incompressible and cold zram0 pages to /jeux SSD backing device

[Service]
Type=oneshot
ExecStart=/usr/local/bin/ps5-zram-writeback
EOF

sudo tee /etc/systemd/system/ps5-zram-writeback.timer >/dev/null <<'EOF'
[Unit]
Description=Periodic zram0 writeback (every 10 minutes)

[Timer]
OnBootSec=3min
OnUnitActiveSec=10min
Persistent=false

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable ps5-zram-writeback.timer
echo "Done. Reboot PS5 to activate zram0 backing_dev on /jeux/.zram-backing (/dev/sdb4)."
