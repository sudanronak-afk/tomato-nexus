#!/usr/bin/env bash
# First start of a new Ubuntu server, run once as root by cloud-init. It installs Docker, builds the platform and starts it.
# The address is <public IP>.sslip.io, a free name that resolves to that IP, so Caddy can get an HTTPS certificate.
# No secret is needed here. Provider keys are typed on the server afterwards, with `sudo nexus-keys`.
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
dir=/opt/tomato-nexus

if [ ! -f /swapfile ]; then  # the build needs more than 2 GB for a moment
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
apt-get update -q
apt-get install -y -q docker.io docker-buildx docker-compose-v2 git openssl curl
systemctl enable --now docker
[ -d "$dir" ] || git clone -q https://github.com/sudanronak-afk/tomato-nexus "$dir"
install -m 755 "$dir/deploy/nexus-keys.sh" /usr/local/bin/nexus-keys

cd "$dir"
./deploy/setup.sh
export COMPOSE_PARALLEL_LIMIT=1  # one image at a time keeps a small server responsive
docker compose build -q migrate
docker compose build -q web
# Asked for last, because a fixed address may be attached while the build runs.
token=$(curl -fsS -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token)
ip=$(curl -fsS -H "X-aws-ec2-metadata-token: $token" http://169.254.169.254/latest/meta-data/public-ipv4)
SITE_ADDRESS="${ip//./-}.sslip.io" ./deploy/setup.sh
docker compose up -d --no-build --wait --wait-timeout 300 web gateway control agent worker backup autoheal
echo "Tomato Nexus is running at https://${ip//./-}.sslip.io"
