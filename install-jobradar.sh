#!/bin/sh
# Install only on an existing Ubuntu host. Does not provision cloud resources.
set -eu
umask 077
if [ "$(id -u)" != 0 ]; then echo 'Run installer as root on the target host.' >&2; exit 1; fi
if [ "$#" != 1 ]; then echo 'Supply the latest history.json export from jobradar-history.' >&2; exit 1; fi
history=$1
test -r "$history"
test -d /run/systemd/system
/usr/bin/python3 -B - "$history" <<'PY'
import json,re,sys
if sys.version_info < (3,9):
    raise SystemExit("Python 3.9 or newer is required")
with open(sys.argv[1]) as stream:
    data=json.load(stream)
if not data["sent"] or not all(isinstance(data[k],list) and all(re.fullmatch("[0-9a-f]{64}",i) for i in data[k]) for k in ["sent","pending"]):
    raise SystemExit("Missing or invalid receipt data")
PY
install -d -m 0755 /opt/jobradar
install -d -m 0700 /etc/jobradar
for file in continuous.py discovery.py history.py jobradar.py report.py boards.json previous_alerts.json
do
    install -m 0644 "$file" "/opt/jobradar/$file"
done
install -m 0644 "$history" /opt/jobradar/history.json
install -m 0644 jobradar.service /etc/systemd/system/jobradar.service
systemd-analyze verify /etc/systemd/system/jobradar.service
systemctl daemon-reload
systemctl enable jobradar.service
systemctl restart jobradar.service
systemctl is-active jobradar.service
