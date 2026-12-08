#!/bin/bash
# Complete rollback for zram writeback setup (safe, no live swapoff).
set -euo pipefail
sudo systemctl disable --now ps5-zram-writeback.timer 2>/dev/null || true
sudo rm -f /etc/systemd/system/systemd-zram-setup@zram0.service.d/writeback.conf \
           /etc/systemd/system/ps5-zram-writeback.timer \
           /etc/systemd/system/ps5-zram-writeback.service \
           /usr/local/bin/ps5-zram-writeback \
           /usr/local/bin/ps5-zram-setup
sudo rmdir /etc/systemd/system/systemd-zram-setup@zram0.service.d 2>/dev/null || true
sudo systemctl daemon-reload
echo "Units removed. After reboot, you may optionally delete /jeux/.zram-backing."
