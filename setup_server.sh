#!/usr/bin/env bash
# ==============================================================================
# Odoo Multi-Instance Server Setup & Initializer (Ubuntu 20.04 / 22.04 / 24.04)
# ==============================================================================

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
YELLOW='\033[1;33m'
BOLD='\033[1m'
NC='\033[0m'

if [[ $EUID -ne 0 ]]; then
   echo -e "${RED}[!] This script must be run as root (use sudo).${NC}"
   exit 1
fi

echo -e "${CYAN}${BOLD}"
echo "================================================================================"
echo "          ODOO MULTI-INSTANCE UBUNTU SERVER INITIALIZER SETUP                   "
echo "================================================================================"
echo -e "${NC}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 1. Update APT & Install Core Dependencies
echo -e "${GREEN}[+] Updating system packages and installing prerequisites...${NC}"
apt-get update
apt-get install -y \
    ca-certificates \
    curl \
    gnupg \
    lsb-release \
    git \
    python3 \
    nginx \
    certbot \
    python3-certbot-nginx \
    fail2ban \
    ufw \
    ssl-cert \
    unzip

systemctl enable --now nginx || true

# 2. Install Docker & Docker Compose Plugin (Official Docker Repository)
if ! command -v docker &> /dev/null; then
    echo -e "${GREEN}[+] Installing Docker Engine and Docker Compose Plugin...${NC}"
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg | gpg --dearmor -o /etc/apt/keyrings/docker.gpg --yes
    chmod a+r /etc/apt/keyrings/docker.gpg

    echo \
      "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
      $(lsb_release -cs) stable" | tee /etc/apt/sources.list.d/docker.list > /dev/null

    apt-get update
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
    systemctl enable --now docker
else
    echo -e "${GREEN}[✓] Docker is already installed.${NC}"
fi

# 3. Create Base Directory Structure
echo -e "${GREEN}[+] Creating directory infrastructure in /opt and /var/www...${NC}"
mkdir -p /opt/odoo-sources
mkdir -p /opt/odoo-instances
mkdir -p /opt/odoo-backups
mkdir -p /var/www/odoo-errors
mkdir -p /var/www/html
mkdir -p /var/log/nginx

# Ensure Fail2Ban logpath glob always matches at least one file on fresh servers
touch /var/log/nginx/odoo_default_access.log

# 4. Configure Branding & Render Custom Error Pages (Light / Dark)
echo -e "${GREEN}[+] Configuring Service Provider branding & error page theme...${NC}"
SERVICE_PROVIDER="${ODOO_SERVICE_PROVIDER:-}"
ERROR_THEME="${ODOO_ERROR_THEME:-}"

if [[ -z "${SERVICE_PROVIDER}" ]]; then
    if [[ -t 0 ]]; then
        read -rp "Enter Service Provider name (e.g. My Company Solution) [Enterprise Cloud Services]: " SERVICE_PROVIDER
    fi
    SERVICE_PROVIDER="${SERVICE_PROVIDER:-Enterprise Cloud Services}"
fi

if [[ -z "${ERROR_THEME}" ]]; then
    if [[ -t 0 ]]; then
        echo "Select Error & Custom Pages Theme:"
        echo "  1) Dark Theme (default)"
        echo "  2) Light Theme"
        read -rp "Choose option (1 or 2) [1]: " THEME_OPT
        if [[ "${THEME_OPT}" == "2" ]]; then
            ERROR_THEME="light"
        else
            ERROR_THEME="dark"
        fi
    else
        ERROR_THEME="dark"
    fi
fi

python3 "${SCRIPT_DIR}/odoo_mgr.py" fix-error-pages \
    --provider="${SERVICE_PROVIDER}" \
    --theme="${ERROR_THEME}" \
    --no-nginx-reload

# 5. Configure Snakeoil SSL for fallback
make-ssl-cert generate-default-snakeoil --force-overwrite || true

# 6. Apply UFW & Docker Firewall Hardening
echo -e "${GREEN}[+] Hardening UFW Firewall and Docker rules...${NC}"
if [[ -f "${SCRIPT_DIR}/security/ufw-docker-setup.sh" ]]; then
    bash "${SCRIPT_DIR}/security/ufw-docker-setup.sh"
fi

# 7. Configure Fail2Ban for Odoo & Nginx
# Note: Only failed POST /web/login (returns 200; success returns 303) is matched
# so normal GET page loads cannot ban users.
echo -e "${GREEN}[+] Setting up Fail2Ban protection for Odoo logins & scans...${NC}"
mkdir -p /etc/fail2ban/jail.d /etc/fail2ban/filter.d

cat << 'EOF' > /etc/fail2ban/jail.d/odoo.conf
[odoo-login]
enabled  = true
port     = http,https
filter   = odoo-login
logpath  = /var/log/nginx/odoo_*_access.log
maxretry = 10
findtime = 600
bantime  = 3600

[odoo-dbmanager-scan]
enabled  = true
port     = http,https
filter   = odoo-dbmanager-scan
logpath  = /var/log/nginx/odoo_*_access.log
maxretry = 3
findtime = 300
bantime  = 86400
EOF

cat << 'EOF' > /etc/fail2ban/filter.d/odoo-login.conf
[Definition]
failregex = ^<HOST> - .* "POST /web/login HTTP/.*" 200
ignoreregex =
EOF

cat << 'EOF' > /etc/fail2ban/filter.d/odoo-dbmanager-scan.conf
[Definition]
failregex = ^<HOST> - .* "(GET|POST) /web/database.* HTTP/.*" 403
ignoreregex =
EOF

systemctl enable --now fail2ban || true
systemctl restart fail2ban || true

# 8. Install odoo-mgr CLI globally
echo -e "${GREEN}[+] Installing 'odoo-mgr' CLI globally to /usr/local/bin/odoo-mgr...${NC}"
chmod +x "${SCRIPT_DIR}/odoo_mgr.py"
ln -sf "${SCRIPT_DIR}/odoo_mgr.py" /usr/local/bin/odoo-mgr

# 9. Install Bash Autocompletion
echo -e "${GREEN}[+] Installing bash autocompletion for odoo-mgr...${NC}"
mkdir -p /etc/bash_completion.d
if [[ -f "${SCRIPT_DIR}/odoo-mgr-completion.bash" ]]; then
    cp "${SCRIPT_DIR}/odoo-mgr-completion.bash" /etc/bash_completion.d/odoo-mgr
    chmod 644 /etc/bash_completion.d/odoo-mgr
fi

# 10. Verify Setup
echo -e "\n${CYAN}${BOLD}================================================================================"
echo "                      SERVER SETUP COMPLETED SUCCESSFULLY!                      "
echo "================================================================================${NC}"
echo -e "You can now run ${GREEN}${BOLD}odoo-mgr${NC} from any directory to manage instances."
echo -e "Try creating an instance now with: ${CYAN}odoo-mgr create${NC}\n"
