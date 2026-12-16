#!/usr/bin/env bash
# ==============================================================================
# Server Cleanup, Vulnerability Scan & Security Hardening Script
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
echo "          SERVER CLEANUP, VULNERABILITY SCAN & HARDENING AUDIT                  "
echo "================================================================================"
echo -e "${NC}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# 1. Detect and Stop Old Non-Docker Odoo Services
echo -e "${GREEN}[1/6] Scanning and decommissioning old host-level Odoo services...${NC}"
OLD_SERVICES=("odoo" "odoo18" "odoo-server" "odoo13" "odoo14" "odoo15" "odoo16" "odoo17" "odoo19")
for svc in "${OLD_SERVICES[@]}"; do
    if systemctl is-active --quiet "$svc" 2>/dev/null; then
        echo -e "  ${YELLOW}Stopping and disabling old service: $svc${NC}"
        systemctl stop "$svc" || true
        systemctl disable "$svc" || true
        systemctl mask "$svc" || true
    fi
done

# 2. Check and Clean Host PostgreSQL if only Docker PostgreSQL is used
if systemctl is-active --quiet postgresql 2>/dev/null; then
    echo -e "  ${YELLOW}[Notice] Host PostgreSQL service is running.${NC}"
    echo -e "  Since your instances use isolated Docker PostgreSQL containers, you can disable the host PostgreSQL."
fi

# 3. Check for Suspicious Cron Jobs & Startup Scripts
echo -e "\n${GREEN}[2/6] Inspecting cron jobs and autostart tasks for unauthorized scripts...${NC}"
echo "--- Root Cron Jobs ---"
crontab -l 2>/dev/null || echo "No root cron jobs found."

echo -e "\n--- User Crontabs ---"
ls -la /var/spool/cron/crontabs/ 2>/dev/null || true

echo -e "\n--- System Cron Directories ---"
ls -la /etc/cron.d/ /etc/cron.daily/ 2>/dev/null || true

# 4. Check Suspicious Files in /tmp, /var/tmp, and /dev/shm
echo -e "\n${GREEN}[3/6] Inspecting temporary directories for suspicious executable files...${NC}"
find /tmp /var/tmp /dev/shm -maxdepth 2 -type f \( -perm -111 -o -name "*.sh" -o -name "*.py" -o -name "*.elf" \) 2>/dev/null || echo "No suspicious executables in /tmp."

# 5. Open Ports & Network Audit
echo -e "\n${GREEN}[4/6] Auditing publicly listening network ports...${NC}"
echo "--------------------------------------------------------------------------------"
ss -tulpn | grep LISTEN || true
echo "--------------------------------------------------------------------------------"
echo -e "${CYAN}Note: Only ports 22 (SSH), 80 (HTTP), and 443 (HTTPS) should be listening on 0.0.0.0 / :::${NC}"

# 6. Apply UFW & Docker Firewall Hardening
echo -e "\n${GREEN}[5/6] Enforcing strict UFW firewall & Docker isolation...${NC}"
if [[ -f "${SCRIPT_DIR}/security/ufw-docker-setup.sh" ]]; then
    bash "${SCRIPT_DIR}/security/ufw-docker-setup.sh"
else
    ufw default deny incoming
    ufw default allow outgoing
    ufw allow 22/tcp comment 'SSH'
    ufw allow 80/tcp comment 'HTTP'
    ufw allow 443/tcp comment 'HTTPS'
    echo "y" | ufw enable
    ufw reload
fi

# 7. Fail2Ban Status Check
echo -e "\n${GREEN}[6/6] Checking Fail2Ban active jails...${NC}"
if ! command -v fail2ban-client &> /dev/null; then
    echo -e "${YELLOW}Fail2ban is not installed. Installing...${NC}"
    apt-get update && apt-get install -y fail2ban
fi
systemctl enable --now fail2ban || true
systemctl restart fail2ban || true
fail2ban-client status || true

echo -e "\n${CYAN}${BOLD}================================================================================"
echo "                         SECURITY AUDIT COMPLETE!                               "
echo "================================================================================${NC}"
