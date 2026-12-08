#!/bin/bash
# Safe tuning for Qwen4 SWA checkpoints (2 -> 4, +126 MiB system RAM) and ps5-llm-watchdog SQL fix.
# Requires restarting llama-server (run when no family chat/agent job is active).
set -euo pipefail
TS=$(date +%Y%m%d-%H%M%S)
sudo cp -a /srv/llm/models.ini "/srv/llm/models.ini.bak-${TS}"
sudo cp -a /usr/local/bin/ps5-llm-watchdog "/usr/local/bin/ps5-llm-watchdog.bak-${TS}"

# 1) Fix missing SQL quotes in ps5-llm-watchdog has_active_agent_job()
sudo sed -i "s/state in (queued,running,stopping)/state in ('queued','running','stopping')/g" /usr/local/bin/ps5-llm-watchdog

# 2) Set swa-checkpoints = 4 under [qwen4-35b-a3b] (if not already present)
python3 - <<'EOF'
from pathlib import Path
p = Path("/srv/llm/models.ini")
txt = p.read_text()
if "swa-checkpoints" not in txt.split("[qwen4-35b-a3b]")[1].split("\n[")[0]:
    txt = txt.replace("[qwen4-35b-a3b]\n", "[qwen4-35b-a3b]\nswa-checkpoints = 4\n", 1)
    p.write_text(txt)
    print("Updated models.ini: swa-checkpoints = 4")
else:
    print("models.ini already sets swa-checkpoints")
EOF

echo "Backups saved with suffix .bak-${TS}. Run 'sudo systemctl restart llama-server' when idle to apply."
