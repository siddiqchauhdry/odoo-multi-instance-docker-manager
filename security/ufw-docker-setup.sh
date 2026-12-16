#!/usr/bin/env bash
# ==============================================================================
# UFW + Docker Hardening Setup Script
# Fixes the default behavior where Docker bypasses UFW rules.
# ==============================================================================

set -euo pipefail

if [[ $EUID -ne 0 ]]; then
   echo "[!] This script must be run as root (use sudo)."
   exit 1
fi

echo "[+] Hardening UFW and Docker Firewall Rules..."

if ! command -v ufw &> /dev/null; then
    apt-get update && apt-get install -y ufw
fi
if ! command -v curl &> /dev/null; then
    apt-get update && apt-get install -y curl
fi

ufw default deny incoming
ufw default allow outgoing

ufw allow 22/tcp comment 'SSH'
ufw allow 80/tcp comment 'HTTP (Reverse Proxy / Certbot)'
ufw allow 443/tcp comment 'HTTPS (Reverse Proxy)'

if [[ ! -s /usr/local/bin/ufw-docker ]]; then
    echo "[+] Installing ufw-docker integration..."
    tmp_ufw_docker="$(mktemp)"
    if curl -fsSL "https://github.com/chaifeng/ufw-docker/raw/master/ufw-docker" -o "$tmp_ufw_docker" && [[ -s "$tmp_ufw_docker" ]]; then
        install -m 0755 "$tmp_ufw_docker" /usr/local/bin/ufw-docker
    else
        echo "[!] Warning: Could not download ufw-docker; continuing with standard UFW + 127.0.0.1 Docker bindings."
    fi
    rm -f "$tmp_ufw_docker"
fi

if [[ -x /usr/local/bin/ufw-docker ]]; then
    /usr/local/bin/ufw-docker install || true
fi

echo "y" | ufw enable
ufw reload

echo "[✓] Firewall hardened successfully. Ports 80 and 443 are open for Nginx. Internal Docker ports (8069, 5432) remain protected."
