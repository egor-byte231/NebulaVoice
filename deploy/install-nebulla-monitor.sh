#!/usr/bin/env bash
set -euo pipefail
if [[ $EUID != 0 ]]; then echo "Run with sudo"; exit 1; fi
cd "$(dirname "$0")/.."
user=Guestmaxtop
home=/home/Guestmaxtop
[[ $(pwd -P) == "$home/NebulaVoice" ]] || { echo "Expected $home/NebulaVoice"; exit 1; }
test -x .venv/bin/python
.venv/bin/python -c 'import aiohttp'
getent group systemd-journal >/dev/null
install -d -m 0700 -o "$user" -g "$(id -gn "$user")" "$home/.nebulla-monitor"
token="$home/.nebulla-monitor/token"
if [[ ! -e "$token" ]]; then
  (umask 077; .venv/bin/python -c 'import secrets; print(secrets.token_hex(32))' > "$token")
fi
chown "$user:$(id -gn "$user")" "$token"
chmod 0600 "$token"
install -m 0644 deploy/nebulla-monitor.service /etc/systemd/system/nebulla-monitor.service
if [[ -d /etc/nginx/snippets ]]; then
  install -m 0644 deploy/nebulla-monitor.nginx.conf /etc/nginx/snippets/nebulla-monitor.conf
fi
systemctl daemon-reload
systemctl enable nebulla-monitor.service
systemctl reset-failed nebulla-monitor.service
systemctl restart nebulla-monitor.service
# Check the actual HTTP listener, not only systemd's transient active state.
if ! .venv/bin/python - <<'PY_CHECK'
import time
import urllib.request
import urllib.error
for _ in range(30):
    try:
        urllib.request.urlopen("http://127.0.0.1:8782/v1/snapshot", timeout=1).close()
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise SystemExit(0)
    except OSError:
        pass
    time.sleep(1)
raise SystemExit(1)
PY_CHECK
then
  echo "Monitor API is not listening. Run: sudo journalctl -u nebulla-monitor -n 80 --no-pager" >&2
  exit 1
fi
systemctl is-active nebulla-monitor.service
echo "Monitor token stored in $token; read it privately on your device."
echo "Include nebulla-monitor.nginx.conf in the existing HTTPS vhost; see NEBULLA_MONITOR.md."
