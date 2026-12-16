# 🚀 Odoo Multi-Instance Docker Deployment & Management Suite

A hardened, automated Python 3 CLI suite to deploy, manage, and secure isolated multi-tenant Odoo instances on Ubuntu servers using Docker, Nginx, Certbot SSL, dynamic host source mounting, and custom error pages.

---

## 📋 Architecture Overview

- **Host Reverse Proxy:** Nginx with automated Let's Encrypt SSL via Certbot (`--webroot`).
- **Port Security:** Odoo (`8069`/`8072`) and PostgreSQL (`5432`) are bound exclusively to `127.0.0.1` and internal Docker bridge networks (never exposed on `0.0.0.0`).
- **Endpoint Protection:** All `/web/database*` endpoints are blocked by default on Nginx (custom 403 error page), while upstream Odoo 403/404/500 responses pass through intact.
- **Dynamic Source Mounting:** Centralized Odoo Community and Enterprise repositories in `/opt/odoo-sources/<version>/` mounted read-only into instances, allowing fast-forward upstream patch updates (`git pull --ff-only`).
- **Persistent Python Dependencies:** Instance `pip` installs target `./python-libs` mounted on `/mnt/python-libs` (`PYTHONPATH=/mnt/python-libs`), surviving container recreations.
- **Docker Log Rotation:** `json-file` log driver capped (`max-size: 50m`, `max-file: 5`) per container.
- **Themed Error Pages & Branding:** Supports **Dark** and **Light** error page themes displaying your configured Service Provider name instead of a hardcoded logo (`odoo-mgr fix-error-pages --theme light --provider "My Company Solution"`).
- **Fail2Ban & UFW:** Protection against failed `POST /web/login` brute-force attempts and `/web/database` scans, plus UFW + `ufw-docker` firewall rules.

---

## 📂 Server Directory Structure

```text
/opt/
├── odoo-sources/                        # Centralized Odoo source repositories
│   ├── 17.0/
│   │   ├── community/                   # git clone https://github.com/odoo/odoo.git -b 17.0
│   │   └── enterprise/                  # git clone https://github.com/odoo/enterprise.git -b 17.0
│   ├── 18.0/
│   └── 19.0/
│
├── odoo-instances/                      # Deployed instances
│   └── <instance_name>/
│       ├── docker-compose.yml           # Isolated Odoo + PostgreSQL stack
│       ├── odoo.conf                    # Hardened Odoo configuration
│       ├── .env                         # Unique instance environment & ports
│       ├── credentials.txt              # Formatted credentials (chmod 600)
│       ├── credentials.json             # JSON credentials for automation (chmod 600)
│       ├── custom-addons/               # Cloned client GitHub repo(s)
│       ├── python-libs/                 # Persistent pip packages (/mnt/python-libs)
│       ├── pip-packages.txt             # Installed pip package log
│       ├── apt-packages.txt             # Installed apt package log
│       ├── filestore/                   # Persistent Odoo filestore
│       └── data/postgres/               # PostgreSQL 16 database storage
│
├── odoo-backups/                        # Storage for DB & Filestore backups
│   ├── 17.0/
│   ├── 18.0/
│   └── 19.0/
│
└── /var/www/odoo-errors/                # Custom Nginx 502/503/504/403 error pages
```

---

## ⚡ Quick Start (Ubuntu Server)

### 1. One-Time Server Initializer
Run the initialization script on your fresh Ubuntu 20.04 / 22.04 / 24.04 server as root:
```bash
sudo bash setup_server.sh
```
This installs Docker Engine, Docker Compose plugin, Nginx, Certbot, Fail2ban, and UFW, sets up `/opt/` and `/var/www/`, deploys custom error pages and Fail2ban rules, and links `odoo-mgr` globally to `/usr/local/bin/odoo-mgr`.

### 2. Populate Odoo Sources
Clone the Odoo versions you want to host into `/opt/odoo-sources/<version>/`:
```bash
sudo mkdir -p /opt/odoo-sources/18.0
sudo git clone --depth 1 -b 18.0 https://github.com/odoo/odoo.git /opt/odoo-sources/18.0/community
sudo git clone --depth 1 -b 18.0 <YOUR_ENTERPRISE_GIT_REPO> /opt/odoo-sources/18.0/enterprise
```

---

## 🛠️ CLI Usage & Command Reference

### 1. Create a New Instance (Interactive Wizard)
```bash
sudo odoo-mgr create
```

### 2. View Instance Credentials & Access Info
```bash
sudo odoo-mgr info <instance_name>
sudo odoo-mgr info <instance_name> --json
```

### 3. Module Operations (`upgrade`, `update-module`, `install-module`)
Both `upgrade` and `update-module` run safely without binding ports `8069`/`8072` (even when the instance is already running) and automatically start containers if stopped:
```bash
# Upgrade / update modules and restart instance
sudo odoo-mgr upgrade <instance_name> sale,account_accountant
sudo odoo-mgr update-module <instance_name> all

# Install new modules
sudo odoo-mgr install-module <instance_name> my_custom_module
```

### 4. Interactive Odoo Python REPL Shell
```bash
sudo odoo-mgr shell <instance_name>
```

### 5. Safe Database Backup & Restoration
Supports `.zip`, `.sql`, `.sql.gz`, and PostgreSQL custom `.dump` / `.backup` archives:
```bash
# Generate full .zip backup
sudo odoo-mgr backup <instance_name>

# Restore into an existing instance (takes a pre-restore safety snapshot first)
sudo odoo-mgr restore-db <instance_name> </path/to/backup.zip>

# Restore and neutralize database for staging (disables crons & outgoing mail, Odoo 16+)
sudo odoo-mgr restore-db <instance_name> </path/to/backup.zip> --neutralize
```

### 6. Dependency Installation (`pip`, `pip-requirements`, `apt`)
```bash
sudo odoo-mgr pip <instance_name> dropbox openpyxl
sudo odoo-mgr pip <instance_name> requirements.txt
sudo odoo-mgr pip-requirements <instance_name>
sudo odoo-mgr apt <instance_name> libldap2-dev
```

### 7. Upstream Odoo Updates & Lifecycle
```bash
sudo odoo-mgr update-sources
sudo odoo-mgr update-sources --version 18.0

odoo-mgr list
sudo odoo-mgr start <instance_name>
sudo odoo-mgr stop <instance_name>
sudo odoo-mgr restart <instance_name>
sudo odoo-mgr logs <instance_name>
sudo odoo-mgr fix-permissions <instance_name>
sudo odoo-mgr fix-error-pages [--theme dark|light] [--provider "My Company Solution"]
sudo odoo-mgr delete <instance_name>
```

### 8. Shell Autocompletion
```bash
sudo odoo-mgr install-completion
source ~/.bashrc
```
