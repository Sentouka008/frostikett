#!/bin/bash
# Installs or updates Frostikett on Raspberry Pi OS or Debian.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
src="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update
apt-get install -y python3-venv fonts-dejavu-core avahi-daemon systemd-timesyncd
apt-get install -y --no-install-recommends cups cups-filters ghostscript poppler-utils
id frostikett >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin frostikett
install -d /opt/frostikett
rm -rf /opt/frostikett/frostikett
cp -r "$src/frostikett" "$src/requirements.txt" /opt/frostikett/
[ -d /opt/frostikett/.venv ] || python3 -m venv /opt/frostikett/.venv
/opt/frostikett/.venv/bin/pip install -r /opt/frostikett/requirements.txt

cat > /usr/local/sbin/frostikett-password <<'P'
#!/bin/bash
set -e
[ "$(id -u)" = 0 ] || { echo "Please run with sudo."; exit 1; }
install -d -m 700 -o frostikett -g frostikett /var/lib/frostikett
cd /opt/frostikett
runuser -u frostikett -- .venv/bin/python -m frostikett set-password --data /var/lib/frostikett
systemctl restart frostikett
P
chmod 755 /usr/local/sbin/frostikett-password

# Network printer: CUPS hands finished pages over to the app.
cat > /usr/lib/cups/backend/frostikett <<'P'
#!/bin/sh
export PYTHONPATH=/opt/frostikett PYTHONDONTWRITEBYTECODE=1
exec /opt/frostikett/.venv/bin/python -m frostikett.cups_backend "$@"
P
chmod 755 /usr/lib/cups/backend/frostikett
systemctl enable --now cups
cupsctl --share-printers --no-remote-admin
# CUPS restarts after that change and refuses requests for a moment.
retry() { for _ in $(seq 15); do "$@" && return; sleep 2; done; echo "Failed: $*" >&2; return 1; }
retry lpadmin -p Frostikett -v frostikett:/ -P "$src/deploy/frostikett.ppd" -D "Frostikett" \
  -o printer-is-shared=true -o printer-error-policy=abort-job -E
retry lpadmin -d Frostikett

install -m 644 "$src/deploy/frostikett.service" /etc/systemd/system/frostikett.service
timedatectl set-ntp true
systemctl daemon-reload
systemctl enable frostikett
systemctl restart frostikett
ip=$(hostname -I | cut -d' ' -f1)
echo
echo "Done. Open in a browser:  http://$ip/  or  http://$(hostname).local/"
echo "The page guides you through the setup. Do it right away:"
echo "until a password is set, anyone on your network can do it."
