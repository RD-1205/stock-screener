#!/usr/bin/env bash
# One-time (and safe to re-run) setup for a fresh Oracle Ubuntu 24.04 ARM VM.
#   sudo bash deploy/server-setup.sh
# Installs Docker Engine + compose plugin, a firewall, fail2ban, automatic
# security updates, locks SSH to keys, and creates /srv/us-screener/*.
set -euo pipefail
[ "$(id -u)" -eq 0 ] || { echo "Run with sudo."; exit 1; }

APP_USER="${SUDO_USER:-ubuntu}"
APP_UID=10001                     # uid the containers run as (see Dockerfile)
BASE=/srv/us-screener
export DEBIAN_FRONTEND=noninteractive

echo "==> apt update/upgrade"
apt-get update -y
apt-get upgrade -y

echo "==> unattended security upgrades, fail2ban, ufw, tools"
apt-get install -y unattended-upgrades fail2ban ufw ca-certificates curl gnupg git acl
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "==> Docker Engine + compose plugin (official apt repo, arm64)"
if ! command -v docker >/dev/null || ! docker compose version >/dev/null 2>&1; then
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
systemctl enable --now docker
usermod -aG docker "$APP_USER"

echo "==> firewall: deny all inbound except SSH"
# Traffic reaches the site through the outbound-only Cloudflare Tunnel, so 80/443
# stay closed. Oracle's Ubuntu images also ship restrictive iptables rules and
# a VCN security list; we add ufw on top and do not open anything else.
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw --force enable

echo "==> fail2ban for ssh"
cat > /etc/fail2ban/jail.d/sshd.local <<'JAIL'
[sshd]
enabled = true
maxretry = 5
findtime = 10m
bantime = 1h
JAIL
systemctl enable --now fail2ban
systemctl restart fail2ban

echo "==> SSH: keys only"
# Safety: refuse to disable passwords if this user has no authorized key.
if [ -s "/home/$APP_USER/.ssh/authorized_keys" ]; then
  cat > /etc/ssh/sshd_config.d/99-hardening.conf <<'SSH'
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
SSH
  sshd -t && systemctl reload ssh
else
  echo "   !! no authorized_keys for $APP_USER: left password auth untouched"
fi

echo "==> data folders in $BASE"
mkdir -p "$BASE/data" "$BASE/backups" "$BASE/cache"
chown -R "$APP_UID:$APP_UID" "$BASE/data" "$BASE/backups" "$BASE/cache"
chmod 750 "$BASE/data" "$BASE/backups" "$BASE/cache"
# Let the login user scp screener.db into data/ (the containers run as uid
# 10001, so the file is chowned to it afterwards -- see DEPLOY.md step 7).
setfacl -m "u:$APP_USER:rwx" "$BASE/data"

cat <<NEXT

Done. Next steps:
  1. LOG OUT and back in (so the docker group applies to $APP_USER).
  2. Upload the database from your Windows PC (deploy/upload-db.ps1), then on the
     server:  sudo chown $APP_UID:$APP_UID $BASE/data/screener.db
  3. cd deploy && cp env.production.example .env && nano .env
  4. docker compose up -d --build
  See deploy/DEPLOY.md.
NEXT
