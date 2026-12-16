#!/usr/bin/env python3
"""
================================================================================
Odoo Instance Manager (odoo-mgr)
Multi-Instance Docker Deployment & Management Suite for Ubuntu
================================================================================
"""

import argparse
import difflib
import gzip
import html
import json
import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import sys
import time
import zipfile
from pathlib import Path

# ==============================================================================
# Global Configuration & Path Constants
# ==============================================================================
BASE_SOURCES_DIR = Path("/opt/odoo-sources")
BASE_INSTANCES_DIR = Path("/opt/odoo-instances")
BASE_BACKUPS_DIR = Path("/opt/odoo-backups")
ERROR_PAGES_DIR = Path("/var/www/odoo-errors")
BRANDING_CONFIG_FILE = Path("/etc/odoo-mgr/branding.json")
NGINX_AVAILABLE_DIR = Path("/etc/nginx/sites-available")
NGINX_ENABLED_DIR = Path("/etc/nginx/sites-enabled")

SCRIPT_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = SCRIPT_DIR / "templates"
LOCAL_ERROR_PAGES_DIR = SCRIPT_DIR / "error_pages"

START_HTTP_PORT = 8069
START_GEVENT_PORT = 8072


# ==============================================================================
# Terminal Color & Styling Utilities
# ==============================================================================
class Colors:
    HEADER = "\033[95m"
    BLUE = "\033[94m"
    CYAN = "\033[96m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    RED = "\033[91m"
    BOLD = "\033[1m"
    UNDERLINE = "\033[4m"
    RESET = "\033[0m"


def print_banner():
    banner = f"""{Colors.CYAN}{Colors.BOLD}
================================================================================
     ____  ____  ____  ____     __  __
    / __ \\/ __ \\/ __ \\/ __ \\   /  |/  /___ _____  ____ _____ ____  _____
   / / / / / / / / / / / / /  / /|_/ / __ `/ __ \\/ __ `/ __ `/ _ \\/ ___/
  / /_/ / /_/ / /_/ / /_/ /  / /  / / /_/ / / / / /_/ / /_/ /  __/ /
  \\____/_____/\\____/\\____/  /_/  /_/\\__,_/_/ /_/\\__,_/\\__, /\\___/_/
                                                     /____/
                 Multi-Instance Docker Deployment Suite
================================================================================{Colors.RESET}"""
    print(banner)


def info(msg):
    print(f"{Colors.BLUE}[INFO]{Colors.RESET} {msg}")


def success(msg):
    print(f"{Colors.GREEN}[✓]{Colors.RESET} {msg}")


def warning(msg):
    print(f"{Colors.YELLOW}[WARNING]{Colors.RESET} {msg}")


def error(msg):
    print(f"{Colors.RED}[ERROR]{Colors.RESET} {msg}")


def ask(prompt, default=None):
    if default is not None:
        p_text = f"{Colors.BOLD}{prompt}{Colors.RESET} [{Colors.CYAN}{default}{Colors.RESET}]: "
    else:
        p_text = f"{Colors.BOLD}{prompt}{Colors.RESET}: "
    val = input(p_text).strip()
    return val if val else default


def ask_choice(prompt, options, default_idx=1):
    print(f"\n{Colors.BOLD}{prompt}{Colors.RESET}")
    for idx, opt in enumerate(options, 1):
        def_tag = f" {Colors.CYAN}(default){Colors.RESET}" if idx == default_idx else ""
        print(f"  {Colors.BOLD}{idx}){Colors.RESET} {opt}{def_tag}")
    while True:
        choice = input(f"Select an option (1-{len(options)}) [{default_idx}]: ").strip()
        if not choice:
            return options[default_idx - 1]
        if choice.isdigit() and 1 <= int(choice) <= len(options):
            return options[int(choice) - 1]
        print(f"{Colors.RED}Invalid selection. Please choose a valid number.{Colors.RESET}")


# ==============================================================================
# Helper Functions: System, Permissions & Instance Config
# ==============================================================================
def require_root():
    """Ensures mutating host/Docker operations run as root."""
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        error("This command requires root privileges. Please run with 'sudo odoo-mgr ...'.")
        sys.exit(1)


def run_cmd(cmd, cwd=None, capture=False, check=True, input_text=None):
    """
    Executes a system command cleanly.
    Accepts a list of arguments (preferred, shell=False) or a shell string.
    """
    use_shell = isinstance(cmd, str)
    try:
        if capture:
            res = subprocess.run(
                cmd,
                shell=use_shell,
                cwd=cwd,
                check=check,
                input=input_text,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            return res.stdout.strip()
        res = subprocess.run(
            cmd,
            shell=use_shell,
            cwd=cwd,
            check=check,
            input=input_text,
            text=input_text is not None,
        )
        return res.returncode == 0
    except subprocess.CalledProcessError as e:
        if capture and e.stderr:
            cmd_str = cmd if isinstance(cmd, str) else " ".join(cmd)
            error(f"Command failed: {cmd_str}\nOutput: {e.stderr.strip()}")
        raise


def compose_exec_flags():
    """Returns ['-T'] when stdin is not a TTY so non-interactive runs do not fail."""
    return [] if sys.stdin.isatty() else ["-T"]


def generate_secure_password(length=32):
    """Generates a cryptographically strong random alphanumeric password."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def read_instance_env(inst_dir):
    """Parses key=value pairs from an instance .env file safely."""
    env_data = {}
    env_file = Path(inst_dir) / ".env"
    if not env_file.exists():
        return env_data

    for raw_line in env_file.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        env_data[key.strip()] = val.strip().strip('"').strip("'")
    return env_data


def get_instance_db_settings(inst_dir, inst_name):
    """Returns (db_name, db_user, version) from .env with safe defaults."""
    env = read_instance_env(inst_dir)
    return (
        env.get("DB_NAME", inst_name),
        env.get("DB_USER", "odoo"),
        env.get("ODOO_VERSION", "17.0"),
    )


def get_instance_dir_or_exit(inst_name):
    """
    Validates that the given instance name exists.
    Never auto-resolves; displays helpful suggestions and exits on mismatch.
    """
    if not inst_name or not str(inst_name).strip():
        error("Instance name cannot be empty.")
        sys.exit(1)

    inst_name = str(inst_name).strip()
    inst_dir = BASE_INSTANCES_DIR / inst_name
    if inst_dir.is_dir():
        return inst_dir

    print(f"\n{Colors.RED}{Colors.BOLD}[!] Error: Instance '{inst_name}' not found.{Colors.RESET}")

    available = []
    if BASE_INSTANCES_DIR.exists():
        available = sorted(d.name for d in BASE_INSTANCES_DIR.iterdir() if d.is_dir())

    if not available:
        print(f"{Colors.YELLOW}No Odoo instances are currently deployed in {BASE_INSTANCES_DIR}.{Colors.RESET}")
        print(f"Use {Colors.CYAN}odoo-mgr create{Colors.RESET} to deploy a new instance.\n")
        sys.exit(1)

    lower_name = inst_name.lower()
    suggestions = [a for a in available if lower_name in a.lower() or a.lower().startswith(lower_name)]
    for fm in difflib.get_close_matches(inst_name, available, n=4, cutoff=0.35):
        if fm not in suggestions:
            suggestions.append(fm)

    if suggestions:
        print(f"\n{Colors.CYAN}{Colors.BOLD}Did you mean one of these?{Colors.RESET}")
        for s in suggestions[:5]:
            print(f"  {Colors.GREEN}• {s}{Colors.RESET}")
    else:
        print(f"\n{Colors.YELLOW}Available instances:{Colors.RESET}")
        for a in available:
            print(f"  {Colors.CYAN}• {a}{Colors.RESET}")

    print(
        f"\nTip: Run {Colors.CYAN}odoo-mgr list{Colors.RESET} to inspect all instances, "
        "or press <Tab> for autocomplete suggestions.\n"
    )
    sys.exit(1)


def get_running_services(inst_dir):
    """Returns the set of currently running Docker Compose services for an instance."""
    try:
        out = run_cmd(
            ["docker", "compose", "ps", "--services", "--filter", "status=running"],
            cwd=inst_dir,
            capture=True,
            check=False,
        )
        return {line.strip() for line in out.splitlines() if line.strip()}
    except Exception:
        return set()


def ensure_service_running(inst_dir, service):
    """Starts the given compose service if it is not currently running."""
    if service not in get_running_services(inst_dir):
        info(f"Starting '{service}' container...")
        run_cmd(["docker", "compose", "up", "-d", service], cwd=inst_dir)


def wait_for_db_ready(inst_dir, db_user="odoo", timeout=60):
    """Waits until PostgreSQL inside the db container accepts connections."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = subprocess.run(
            ["docker", "compose", "exec", "-T", "db", "pg_isready", "-U", db_user, "-d", "postgres"],
            cwd=inst_dir,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if res.returncode == 0:
            return True
        time.sleep(1)
    raise RuntimeError(f"PostgreSQL container did not become ready within {timeout}s.")


def append_unique_lines(file_path, items):
    """Appends non-empty lines to a tracking file without duplicates."""
    existing = []
    if file_path.exists():
        existing = [line.strip() for line in file_path.read_text().splitlines() if line.strip()]
    changed = False
    for item in items:
        clean = item.strip()
        if clean and clean not in existing:
            existing.append(clean)
            changed = True
    if changed or not file_path.exists():
        file_path.write_text("\n".join(existing) + ("\n" if existing else ""))


def validate_module_list(modules):
    """Normalizes and validates comma/space-separated Odoo module names."""
    if isinstance(modules, (list, tuple)):
        joined = ",".join(modules)
    else:
        joined = str(modules)
    parts = [p.strip() for p in re.split(r"[\s,]+", joined) if p.strip()]
    if not parts:
        raise ValueError("No module names specified.")
    for mod in parts:
        if not re.match(r"^[a-zA-Z0-9_]+$", mod):
            raise ValueError(f"Invalid module name: '{mod}'")
    return ",".join(parts)


# ==============================================================================
# Shell Autocompletion
# ==============================================================================
def print_completion_script():
    """Outputs the bash completion script to standard output."""
    comp_file = SCRIPT_DIR / "odoo-mgr-completion.bash"
    if comp_file.exists():
        sys.stdout.write(comp_file.read_text())
    else:
        error(f"Completion file not found at {comp_file}")
        sys.exit(1)


def install_completion_script():
    """Installs bash completion script system-wide and in user shell rc."""
    comp_file = SCRIPT_DIR / "odoo-mgr-completion.bash"
    if not comp_file.exists():
        error(f"Completion script not found at {comp_file}")
        sys.exit(1)

    comp_content = comp_file.read_text()
    installed = False

    sys_dir = Path("/etc/bash_completion.d")
    target_file = sys_dir / "odoo-mgr"
    try:
        if sys_dir.exists():
            target_file.write_text(comp_content)
            target_file.chmod(0o644)
            success(f"Bash completion installed system-wide: {target_file}")
            installed = True
    except PermissionError:
        pass
    except Exception as e:
        warning(f"Could not install system-wide to {target_file}: {e}")

    sudo_user = os.environ.get("SUDO_USER")
    home_dir = Path(f"~{sudo_user}").expanduser() if sudo_user else Path.home()
    shell_rc_candidates = [
        home_dir / ".bashrc",
        home_dir / ".bash_profile",
        home_dir / ".profile",
        home_dir / ".zshrc",
    ]
    target_rc = next((rc for rc in shell_rc_candidates if rc.exists()), home_dir / ".bashrc")
    hook_str = f"source {comp_file.resolve()}"
    try:
        content = target_rc.read_text() if target_rc.exists() else ""
        if "odoo-mgr-completion.bash" not in content and hook_str not in content:
            with open(target_rc, "a") as f:
                f.write(f"\n# Odoo Manager Autocompletion\n{hook_str}\n")
            success(f"Added completion hook to {target_rc}")
        else:
            info(f"Completion hook is already configured in {target_rc}")
        installed = True
    except Exception as e:
        warning(f"Could not update {target_rc}: {e}")

    if installed:
        print(f"\n{Colors.GREEN}{Colors.BOLD}✓ Autocompletion installed successfully!{Colors.RESET}")
        print("To activate it in your current terminal session immediately, run:")
        print(f"  {Colors.CYAN}source {target_rc}{Colors.RESET}  (or: {Colors.CYAN}source {comp_file.resolve()}{Colors.RESET})\n")
    else:
        warning("Could not automatically install completion hook.")
        print(f"You can activate it manually by running:\n  {Colors.CYAN}source {comp_file.resolve()}{Colors.RESET}\n")


# ==============================================================================
# Port Allocation (Collision-Free Across All Instances)
# ==============================================================================
def get_allocated_ports():
    """Scans all existing instance .env files to collect all allocated ports."""
    used_ports = set()
    if BASE_INSTANCES_DIR.exists():
        for inst_dir in BASE_INSTANCES_DIR.iterdir():
            if not inst_dir.is_dir():
                continue
            env = read_instance_env(inst_dir)
            for key in ("HTTP_PORT", "GEVENT_PORT"):
                val = env.get(key)
                if val and val.isdigit():
                    used_ports.add(int(val))
    return used_ports


def is_port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def get_next_available_ports():
    """Finds the next unused HTTP and Gevent port pair across all instances and host sockets."""
    used_ports = get_allocated_ports()
    p_http = START_HTTP_PORT
    while p_http in used_ports or is_port_in_use(p_http):
        p_http += 1
    used_ports.add(p_http)

    p_gevent = START_GEVENT_PORT
    while p_gevent in used_ports or is_port_in_use(p_gevent):
        p_gevent += 1
    return p_http, p_gevent


# ==============================================================================
# Source Repository Inspection & Dynamic Version Detection
# ==============================================================================
def get_available_odoo_versions(edition="Community"):
    """Scans /opt/odoo-sources dynamically for installed Odoo versions."""
    if not BASE_SOURCES_DIR.exists():
        return []

    valid_versions = []
    for item in sorted(BASE_SOURCES_DIR.iterdir()):
        if not item.is_dir():
            continue
        has_community = (item / "community").exists()
        has_enterprise = (item / "enterprise").exists()
        if edition == "Community" and has_community:
            valid_versions.append(item.name)
        elif edition == "Enterprise" and has_community and has_enterprise:
            valid_versions.append(item.name)
    return valid_versions


def clone_odoo_source(version, edition="Community"):
    """Clones Odoo source code for a specific version if missing."""
    if not re.match(r"^[0-9]+(\.[0-9]+)?$", version):
        raise ValueError(f"Invalid Odoo version string: '{version}'")

    info(f"Setting up Odoo sources for version {version} ({edition})...")
    v_dir = BASE_SOURCES_DIR / version
    v_dir.mkdir(parents=True, exist_ok=True)

    comm_dir = v_dir / "community"
    if not comm_dir.exists():
        info(f"Cloning Odoo Community {version} from official GitHub repository...")
        run_cmd(["git", "clone", "--depth", "1", "--branch", version, "https://github.com/odoo/odoo.git", str(comm_dir)])
        success(f"Community {version} cloned.")

    if edition == "Enterprise":
        ent_dir = v_dir / "enterprise"
        if not ent_dir.exists():
            print(f"\n{Colors.YELLOW}Enterprise repository requires authentication.{Colors.RESET}")
            repo_url = ask("Enter Odoo Enterprise Git repository URL", default="https://github.com/odoo/enterprise.git")
            run_cmd(["git", "clone", "--depth", "1", "--branch", version, repo_url, str(ent_dir)])
            success(f"Enterprise {version} cloned.")


# ==============================================================================
# Backup Compatibility & Inspection
# ==============================================================================
def detect_backup_format(backup_file):
    """Detects backup format from extension and file magic bytes."""
    suffix = backup_file.suffix.lower()
    if suffix == ".zip":
        return "zip"
    if suffix == ".gz" or backup_file.name.lower().endswith(".sql.gz"):
        return "sql.gz"
    try:
        with open(backup_file, "rb") as f:
            magic = f.read(5)
        if magic == b"PGDMP":
            return "pg_custom"
    except OSError:
        pass
    if suffix in (".dump", ".backup"):
        return "pg_custom"
    return "sql"


def inspect_backup_file(backup_path):
    """Reads metadata/manifest from a backup file (.zip / .sql / .dump) to detect version."""
    backup_file = Path(backup_path)
    if not backup_file.exists():
        return None, "File does not exist"

    version_detected = None
    db_name = None

    if backup_file.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(backup_file, "r") as z:
                if "manifest.json" in z.namelist():
                    manifest_data = json.loads(z.read("manifest.json").decode("utf-8"))
                    version_detected = manifest_data.get("version", manifest_data.get("odoo_version"))
                    db_name = manifest_data.get("db_name")
                elif "dump.sql" in z.namelist():
                    with z.open("dump.sql") as dump_f:
                        for _ in range(200):
                            line = dump_f.readline().decode("utf-8", errors="ignore")
                            if "odoo" in line.lower() or "server_version" in line.lower():
                                m = re.search(r"([1-9][0-9]\.[0-9])", line)
                                if m:
                                    version_detected = m.group(1)
                                    break
        except Exception as e:
            return None, f"Error inspecting ZIP backup: {e}"

    return {
        "version": version_detected,
        "db_name": db_name,
        "filename": backup_file.name,
        "size_mb": round(backup_file.stat().st_size / (1024 * 1024), 2),
    }, None


def get_available_backups(version=None):
    """Lists backup files in backup depot."""
    backups = []
    search_dirs = [BASE_BACKUPS_DIR]
    if version:
        search_dirs.append(BASE_BACKUPS_DIR / version)

    for s_dir in search_dirs:
        if s_dir.exists():
            for pattern in ("*.zip", "*.sql", "*.sql.gz", "*.dump", "*.backup"):
                backups.extend(s_dir.glob(pattern))
    return sorted(set(backups), key=lambda x: x.stat().st_mtime, reverse=True)


# ==============================================================================
# Error Pages Branding, Deployment & Permissions Fix
# ==============================================================================
DEFAULT_SERVICE_PROVIDER = "Enterprise Cloud Services"
DEFAULT_ERROR_THEME = "dark"


def load_branding_config():
    """Loads persisted error page branding/theme config if available."""
    if not BRANDING_CONFIG_FILE.exists():
        return None
    try:
        data = json.loads(BRANDING_CONFIG_FILE.read_text())
        provider = str(data.get("service_provider", "")).strip()
        theme = str(data.get("theme", "")).strip().lower()
        if provider and theme in ("light", "dark"):
            return {"service_provider": provider, "theme": theme}
    except Exception:
        pass
    return None


def save_branding_config(service_provider, theme):
    """Persists error page branding and theme selection."""
    clean_theme = theme.strip().lower()
    if clean_theme not in ("light", "dark"):
        raise ValueError(f"Unsupported theme '{theme}'. Choose 'light' or 'dark'.")
    clean_provider = service_provider.strip() or DEFAULT_SERVICE_PROVIDER
    BRANDING_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    BRANDING_CONFIG_FILE.write_text(
        json.dumps({"service_provider": clean_provider, "theme": clean_theme}, indent=2) + "\n"
    )
    return {"service_provider": clean_provider, "theme": clean_theme}


def prompt_branding_config(current=None):
    """Interactively prompts for Service Provider name and light/dark page theme."""
    cur_provider = (current or {}).get("service_provider") or DEFAULT_SERVICE_PROVIDER
    cur_theme = (current or {}).get("theme") or DEFAULT_ERROR_THEME

    provider = ask(
        "Service Provider name (shown instead of logo, e.g. My Company Solution)",
        default=cur_provider,
    )
    default_idx = 2 if cur_theme == "light" else 1
    theme_choice = ask_choice(
        "Select Error & Custom Pages Color Theme:",
        ["Dark Theme", "Light Theme"],
        default_idx=default_idx,
    )
    theme = "light" if "Light" in theme_choice else "dark"
    return save_branding_config(provider, theme)


def ensure_error_pages_installed(service_provider=None, theme=None, interactive=False):
    """Renders themed custom error pages to /var/www/odoo-errors and sets safe permissions."""
    saved = load_branding_config()

    if service_provider is not None or theme is not None:
        resolved_provider = (
            service_provider.strip() if service_provider else (saved or {}).get("service_provider", DEFAULT_SERVICE_PROVIDER)
        )
        resolved_theme = (
            theme.strip().lower() if theme else (saved or {}).get("theme", DEFAULT_ERROR_THEME)
        )
        branding = save_branding_config(resolved_provider, resolved_theme)
    elif saved:
        branding = saved
    elif interactive and sys.stdin.isatty():
        branding = prompt_branding_config()
    else:
        branding = {"service_provider": DEFAULT_SERVICE_PROVIDER, "theme": DEFAULT_ERROR_THEME}

    escaped_provider = html.escape(branding["service_provider"], quote=True)
    chosen_theme = branding["theme"]

    ERROR_PAGES_DIR.mkdir(parents=True, exist_ok=True)
    if LOCAL_ERROR_PAGES_DIR.exists():
        for page in LOCAL_ERROR_PAGES_DIR.glob("*.html"):
            rendered = (
                page.read_text()
                .replace("${THEME}", chosen_theme)
                .replace("${SERVICE_PROVIDER}", escaped_provider)
            )
            (ERROR_PAGES_DIR / page.name).write_text(rendered)

    try:
        ERROR_PAGES_DIR.chmod(0o755)
        for p in ERROR_PAGES_DIR.glob("*"):
            p.chmod(0o644 if p.is_file() else 0o755)
    except OSError:
        pass
    return branding


def fix_instance_permissions(inst_name):
    """Ensures filestore, python-libs, and custom-addons have safe ownership and permissions."""
    inst_dir = get_instance_dir_or_exit(inst_name)

    info(f"Setting permissions on filestore and addons for '{inst_name}'...")
    try:
        ensure_service_running(inst_dir, "odoo")

        custom_addons_dir = inst_dir / "custom-addons"
        python_libs_dir = inst_dir / "python-libs"
        if custom_addons_dir.exists():
            run_cmd(["chmod", "-R", "u+rwX,go+rX,go-w", str(custom_addons_dir)], check=False)
        if python_libs_dir.exists():
            run_cmd(["chmod", "-R", "u+rwX,go+rX,go-w", str(python_libs_dir)], check=False)

        exec_flags = compose_exec_flags()
        run_cmd(
            ["docker", "compose", "exec", *exec_flags, "-u", "0", "odoo",
             "chown", "-R", "odoo:odoo", "/var/lib/odoo", "/mnt/custom-addons"],
            cwd=inst_dir,
            check=False,
        )
        run_cmd(
            ["docker", "compose", "exec", *exec_flags, "-u", "0", "odoo",
             "chmod", "-R", "750", "/var/lib/odoo"],
            cwd=inst_dir,
            check=False,
        )
        success(f"Permissions updated for '{inst_name}'.")
    except Exception as e:
        warning(f"Could not update permissions: {e}")


# ==============================================================================
# Core Wizard: Create Instance
# ==============================================================================
def create_instance():
    print_banner()
    print(f"\n{Colors.BOLD}{Colors.HEADER}=== CREATE NEW ODOO INSTANCE ==={Colors.RESET}\n")

    # 1. Instance Name
    while True:
        inst_name = ask("1. Instance Name (e.g. client_alpha)").strip().lower()
        if not re.match(r"^[a-z0-9][a-z0-9_-]*$", inst_name):
            error("Instance name must start with a letter/digit and contain only lowercase letters, numbers, hyphens, or underscores.")
            continue
        inst_dir = BASE_INSTANCES_DIR / inst_name
        if inst_dir.exists():
            error(f"Instance '{inst_name}' already exists at {inst_dir}. Please choose another name.")
            continue
        break

    # 2. Edition (Community vs Enterprise)
    edition = ask_choice("2. Select Odoo Edition:", ["Community", "Enterprise"], default_idx=1)

    # 3. Odoo Version
    available_versions = get_available_odoo_versions(edition)
    if not available_versions:
        warning(f"No installed Odoo sources found for {edition} in {BASE_SOURCES_DIR}.")
        if (ask("Would you like to clone a new Odoo version now? (y/n)", default="y") or "n").lower() == "y":
            new_version = ask("Enter Odoo version to clone (e.g. 17.0, 18.0, 19.0)", default="18.0")
            clone_odoo_source(new_version, edition)
            available_versions = get_available_odoo_versions(edition)

        if not available_versions:
            error(f"Cannot proceed without valid Odoo {edition} sources.")
            return

    version = ask_choice("3. Select Odoo Version:", available_versions, default_idx=len(available_versions))

    # 4. Database Strategy
    db_choice = ask_choice(
        "4. Database Initialization:",
        ["Initialize clean new database", "Restore from existing backup file"],
        default_idx=1,
    )

    backup_to_restore = None
    if "Restore" in db_choice:
        found_backups = get_available_backups(version)
        if found_backups:
            b_options = [f"{b.name} ({round(b.stat().st_size / (1024 * 1024), 1)} MB)" for b in found_backups]
            b_options.append("Specify custom file path")
            sel_b = ask_choice("Select backup file to restore:", b_options, default_idx=1)
            if sel_b == "Specify custom file path":
                backup_to_restore = Path(ask("Enter full path to backup file (.zip / .dump / .sql)"))
            else:
                backup_to_restore = found_backups[b_options.index(sel_b)]
        else:
            backup_to_restore = Path(ask("No backups found in depot. Enter full path to backup file"))

        if backup_to_restore:
            meta, err = inspect_backup_file(backup_to_restore)
            if meta:
                info(f"Backup inspected: File size {meta['size_mb']} MB")
                if meta["version"]:
                    info(f"Detected Odoo Version in backup: {meta['version']}")
                    if not meta["version"].startswith(version.split(".")[0]):
                        warning(f"Backup version ({meta['version']}) may be incompatible with selected Odoo {version}!")
                        if (ask("Proceed anyway? (y/n)", default="n") or "n").lower() != "y":
                            return
            elif err:
                error(f"Backup check failed: {err}")
                return

    # 5. Custom Addons Git Repo
    has_custom_addons = (ask("5. Do you have a custom addons Git repository to clone? (y/n)", default="n") or "n").lower() == "y"
    addons_repo_url = None
    addons_branch = None
    if has_custom_addons:
        addons_repo_url = ask("Enter Git repository URL (HTTPS or SSH)")
        addons_branch = ask("Enter Branch / Tag", default=version)

    # 6. Domain Name & SSL Email
    while True:
        domain = ask("6. Domain name for this instance (e.g. erp.client.com)").strip().lower()
        if re.match(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", domain):
            break
        error("Please enter a valid domain name (e.g. erp.client.com).")

    certbot_email = os.environ.get("ODOO_CERTBOT_EMAIL") or ask(
        "   Email for Let's Encrypt expiry alerts (leave blank to skip)", default=""
    )

    info(f"Checking DNS resolution for {domain}...")
    try:
        resolved_ip = socket.gethostbyname(domain)
        info(f"Domain {domain} resolves to: {resolved_ip}")
    except socket.gaierror:
        warning(f"Domain {domain} could not be resolved yet. Make sure your DNS A-Record points to this server before SSL issuance.")

    branding = load_branding_config()
    if not branding:
        print(f"\n{Colors.BOLD}7. Custom Error Pages Branding & Theme (one-time setup):{Colors.RESET}")
        branding = prompt_branding_config()

    # Confirmation
    print(f"\n{Colors.BOLD}{Colors.HEADER}=== DEPLOYMENT SUMMARY ==={Colors.RESET}")
    print(f"  • Instance Name : {Colors.CYAN}{inst_name}{Colors.RESET}")
    print(f"  • Edition       : {Colors.CYAN}{edition}{Colors.RESET}")
    print(f"  • Version       : {Colors.CYAN}{version}{Colors.RESET}")
    print(f"  • Database Mode : {Colors.CYAN}{'Restore (' + backup_to_restore.name + ')' if backup_to_restore else 'Fresh Database'}{Colors.RESET}")
    print(f"  • Domain        : {Colors.CYAN}{domain}{Colors.RESET}")
    print(f"  • Page Branding : {Colors.CYAN}{branding['service_provider']} ({branding['theme']} theme){Colors.RESET}")
    if addons_repo_url:
        print(f"  • Custom Addons : {Colors.CYAN}{addons_repo_url} ({addons_branch}){Colors.RESET}")

    if (ask("\nProceed with deployment? (y/n)", default="y") or "n").lower() != "y":
        info("Deployment cancelled.")
        return

    # Execution with rollback on failure
    info("Starting instance provisioning...")
    created_dir = False
    try:
        ensure_error_pages_installed()
        inst_dir.mkdir(parents=True, exist_ok=True)
        created_dir = True
        custom_addons_dir = inst_dir / "custom-addons"
        custom_addons_dir.mkdir(parents=True, exist_ok=True)
        python_libs_dir = inst_dir / "python-libs"
        python_libs_dir.mkdir(parents=True, exist_ok=True)
        filestore_dir = inst_dir / "filestore"
        filestore_dir.mkdir(parents=True, exist_ok=True)
        pgdata_dir = inst_dir / "data" / "postgres"
        pgdata_dir.mkdir(parents=True, exist_ok=True)

        admin_passwd = generate_secure_password(32)
        db_user = "odoo"
        db_password = generate_secure_password(32)
        http_port, gevent_port = get_next_available_ports()
        db_name = inst_name

        if addons_repo_url:
            info("Cloning custom addons repository...")
            try:
                run_cmd(["git", "clone", "--branch", addons_branch, addons_repo_url, str(custom_addons_dir)])
                success("Custom addons cloned.")
            except Exception as e:
                warning(f"Could not clone custom addons: {e}. You can populate {custom_addons_dir} manually.")

        comm_src_path = str(BASE_SOURCES_DIR / version / "community")
        ent_src_path = str(BASE_SOURCES_DIR / version / "enterprise") if edition == "Enterprise" else ""

        if edition == "Enterprise":
            addons_path = "/mnt/enterprise-addons,/mnt/odoo-community/addons,/mnt/custom-addons"
            ent_vol_line = f"      - {ent_src_path}:/mnt/enterprise-addons:ro"
        else:
            addons_path = "/mnt/odoo-community/addons,/mnt/custom-addons"
            ent_vol_line = ""

        major_ver = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 17
        without_demo_val = "True" if major_ver >= 19 else "all"

        conf_template = (TEMPLATES_DIR / "odoo.conf.template").read_text()
        conf_content = (
            conf_template.replace("${DB_USER}", db_user)
            .replace("${DB_PASSWORD}", db_password)
            .replace("${DB_NAME}", db_name)
            .replace("${ADMIN_PASSWORD}", admin_passwd)
            .replace("${ADDONS_PATH}", addons_path)
            .replace("${WORKERS}", "2")
            .replace("${WITHOUT_DEMO}", without_demo_val)
        )
        (inst_dir / "odoo.conf").write_text(conf_content)

        compose_template = (TEMPLATES_DIR / "docker-compose.yml.template").read_text()
        compose_content = (
            compose_template.replace("${INSTANCE_NAME}", inst_name)
            .replace("${DB_USER}", db_user)
            .replace("${DB_PASSWORD}", db_password)
            .replace("${ODOO_VERSION}", version)
            .replace("${HTTP_PORT}", str(http_port))
            .replace("${GEVENT_PORT}", str(gevent_port))
            .replace("${COMMUNITY_SRC_PATH}", comm_src_path)
            .replace("${ENTERPRISE_VOLUME_LINE}", ent_vol_line)
            .replace("${CPU_LIMIT}", "2.0")
            .replace("${MEMORY_LIMIT}", "4096M")
        )
        (inst_dir / "docker-compose.yml").write_text(compose_content)

        env_content = (
            f"INSTANCE_NAME={inst_name}\n"
            f"EDITION={edition}\n"
            f"ODOO_VERSION={version}\n"
            f"DOMAIN={domain}\n"
            f"HTTP_PORT={http_port}\n"
            f"GEVENT_PORT={gevent_port}\n"
            f"DB_NAME={db_name}\n"
            f"DB_USER={db_user}\n"
            f"DB_PASSWORD={db_password}\n"
            f"ADMIN_PASSWORD={admin_passwd}\n"
            f"CREATED_AT={time.strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        (inst_dir / ".env").write_text(env_content)

        cred_data = {
            "instance_name": inst_name,
            "edition": edition,
            "version": version,
            "domain": domain,
            "url": f"https://{domain}",
            "database_name": db_name,
            "database_user": db_user,
            "database_password": db_password,
            "admin_master_password": admin_passwd,
            "internal_http_port": http_port,
            "internal_gevent_port": gevent_port,
            "paths": {
                "instance_root": str(inst_dir),
                "custom_addons": str(custom_addons_dir),
                "python_libs": str(python_libs_dir),
                "filestore": str(filestore_dir),
            },
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (inst_dir / "credentials.json").write_text(json.dumps(cred_data, indent=4))

        cred_txt = (
            "================================================================================\n"
            "ODOO INSTANCE ACCESS CREDENTIALS & INFORMATION\n"
            "================================================================================\n"
            f"Instance Name        : {inst_name}\n"
            f"Edition / Version    : {edition} / Odoo {version}\n"
            f"Domain URL           : https://{domain}\n"
            f"Database Name        : {db_name}\n"
            f"Master Password      : {admin_passwd}\n"
            f"Database User        : {db_user}\n"
            f"Database Password    : {db_password}\n"
            f"Local HTTP Port      : {http_port}\n"
            f"Local Gevent Port    : {gevent_port}\n"
            f"Instance Path        : {inst_dir}\n"
            f"Custom Addons Path   : {custom_addons_dir}\n"
            f"Python Libs Path     : {python_libs_dir}\n"
            f"Filestore Path       : {filestore_dir}\n"
            f"Created At           : {cred_data['created_at']}\n"
            "================================================================================\n"
            "SECURITY NOTICE: Keep this file secure (chmod 600). Do not expose master password.\n"
        )
        (inst_dir / "credentials.txt").write_text(cred_txt)

        for secret_file in (".env", "credentials.json", "credentials.txt"):
            os.chmod(inst_dir / secret_file, 0o600)

        if backup_to_restore:
            info("Starting PostgreSQL container for backup restoration...")
            run_cmd(["docker", "compose", "up", "-d", "db"], cwd=inst_dir)
            wait_for_db_ready(inst_dir, db_user=db_user)
            info(f"Restoring database from {backup_to_restore.name}...")
            ok = restore_database_to_instance(inst_name, backup_to_restore, is_new_install=True)
            if not ok:
                raise RuntimeError("Initial backup restoration failed.")
        else:
            info("Starting Docker containers (PostgreSQL & Odoo)...")
            run_cmd(["docker", "compose", "up", "-d"], cwd=inst_dir)
            success("Docker containers launched.")
            fix_instance_permissions(inst_name)

        info(f"Configuring Nginx reverse proxy and SSL for {domain}...")
        setup_nginx_ssl(inst_name, domain, http_port, gevent_port, email=certbot_email)
        print_instance_summary(cred_data)

    except (Exception, KeyboardInterrupt) as e:
        error(f"Provisioning aborted/failed: {e}")
        if created_dir and inst_dir.exists():
            warning(f"Cleaning up partial instance at {inst_dir}...")
            run_cmd(["docker", "compose", "down", "-v"], cwd=inst_dir, check=False)
            shutil.rmtree(inst_dir, ignore_errors=True)
        return


# ==============================================================================
# Nginx & Certbot SSL Setup
# ==============================================================================
def render_nginx_site(inst_name, domain, http_port, gevent_port, cert_path, key_path):
    template_path = TEMPLATES_DIR / "nginx.conf.template"
    if not template_path.exists():
        raise FileNotFoundError(f"Nginx template not found at {template_path}")

    safe_name = inst_name.replace("-", "_")
    nginx_conf_file = NGINX_AVAILABLE_DIR / f"odoo_{inst_name}.conf"
    enabled_link = NGINX_ENABLED_DIR / f"odoo_{inst_name}.conf"

    template = template_path.read_text()
    nginx_content = (
        template.replace("${INSTANCE_SAFE}", safe_name)
        .replace("${DOMAIN}", domain)
        .replace("${HTTP_PORT}", str(http_port))
        .replace("${GEVENT_PORT}", str(gevent_port))
        .replace("${SSL_CERT_PATH}", cert_path)
        .replace("${SSL_KEY_PATH}", key_path)
    )

    NGINX_AVAILABLE_DIR.mkdir(parents=True, exist_ok=True)
    NGINX_ENABLED_DIR.mkdir(parents=True, exist_ok=True)
    nginx_conf_file.write_text(nginx_content)

    if not (enabled_link.is_symlink() or enabled_link.exists()):
        enabled_link.symlink_to(nginx_conf_file)

    run_cmd(["nginx", "-t"])
    run_cmd(["systemctl", "reload", "nginx"])


def setup_nginx_ssl(inst_name, domain, http_port, gevent_port, email=""):
    """Configures Nginx server block first, then obtains Let's Encrypt SSL via webroot."""
    ensure_error_pages_installed()
    Path("/var/www/html").mkdir(parents=True, exist_ok=True)

    le_cert = f"/etc/letsencrypt/live/{domain}/fullchain.pem"
    le_key = f"/etc/letsencrypt/live/{domain}/privkey.pem"
    snake_cert = "/etc/ssl/certs/ssl-cert-snakeoil.pem"
    snake_key = "/etc/ssl/private/ssl-cert-snakeoil.key"

    has_le_ssl = os.path.exists(le_cert) and os.path.exists(le_key)
    if not has_le_ssl and not (os.path.exists(snake_cert) and os.path.exists(snake_key)):
        run_cmd(["make-ssl-cert", "generate-default-snakeoil", "--force-overwrite"], check=False)

    initial_cert = le_cert if has_le_ssl else snake_cert
    initial_key = le_key if has_le_ssl else snake_key

    try:
        render_nginx_site(inst_name, domain, http_port, gevent_port, initial_cert, initial_key)
    except Exception as e:
        warning(f"Could not configure initial Nginx server block: {e}")
        return

    if not has_le_ssl:
        info(f"Obtaining Let's Encrypt SSL certificate for {domain} via webroot...")
        certbot_cmd = [
            "certbot", "certonly", "--webroot", "-w", "/var/www/html",
            "-d", domain, "--non-interactive", "--agree-tos",
        ]
        if email:
            certbot_cmd += ["--email", email]
        else:
            certbot_cmd += ["--register-unsafely-without-email"]

        try:
            run_cmd(certbot_cmd, check=False)
            has_le_ssl = os.path.exists(le_cert) and os.path.exists(le_key)
            if has_le_ssl:
                render_nginx_site(inst_name, domain, http_port, gevent_port, le_cert, le_key)
                success(f"SSL certificate issued and enabled for {domain}.")
            else:
                warning(
                    f"Let's Encrypt issuance failed; keeping temporary snakeoil SSL for {domain}. "
                    f"Run 'certbot --nginx -d {domain}' once DNS points to this server."
                )
        except Exception as e:
            warning(f"Certbot issuance error (snakeoil SSL remains active): {e}")
    else:
        success("Nginx configured with existing Let's Encrypt SSL certificate.")


# ==============================================================================
# Library Installation (pip & apt)
# ==============================================================================
def _container_has_persistent_pylibs(inst_dir):
    res = subprocess.run(
        ["docker", "compose", "exec", "-T", "odoo", "test", "-d", "/mnt/python-libs"],
        cwd=inst_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def _parse_pip_targets(target):
    tokens = target.split() if isinstance(target, str) else list(target)
    req_files = []
    pkg_specs = []
    skip_next = False
    for idx, tok in enumerate(tokens):
        if skip_next:
            skip_next = False
            continue
        if tok == "-r" and idx + 1 < len(tokens):
            req_files.append(tokens[idx + 1])
            skip_next = True
        elif tok.startswith("-r") and len(tok) > 2:
            req_files.append(tok[2:])
        elif tok.endswith(".txt"):
            req_files.append(tok)
        else:
            pkg_specs.append(tok)
    return req_files, pkg_specs


def _resolve_req_file(inst_dir, txt):
    fpath = Path(txt)
    if fpath.exists():
        return fpath
    if (inst_dir / txt).exists():
        return inst_dir / txt
    matches = [
        m for m in inst_dir.glob(f"**/{txt}")
        if "data/postgres" not in str(m) and "python-libs" not in str(m)
    ]
    return matches[0] if matches else None


def install_pip_packages(inst_name, target):
    """
    Installs Python packages or requirements (.txt) files for an instance.
    Uses persistent /mnt/python-libs when available; falls back to container site-packages for older instances.
    """
    inst_dir = get_instance_dir_or_exit(inst_name)
    ensure_service_running(inst_dir, "odoo")
    persistent = _container_has_persistent_pylibs(inst_dir)

    req_files, pkg_specs = _parse_pip_targets(target)
    installed_any = False

    pip_base = (
        ["pip3", "install", "--no-cache-dir", "--target", "/mnt/python-libs", "--upgrade"]
        if persistent
        else ["pip3", "install", "--no-cache-dir", "--break-system-packages"]
    )
    if not persistent:
        warning("Legacy compose layout without /mnt/python-libs detected; pip packages will only live in this container.")

    for txt in req_files:
        actual_file = _resolve_req_file(inst_dir, txt)
        if not actual_file:
            error(f"Requirements file '{txt}' not found in {inst_dir}.")
            continue
        info(f"Installing Python requirements from {actual_file} into '{inst_name}'...")
        try:
            req_content = actual_file.read_text()
            run_cmd(
                ["docker", "compose", "exec", "-T", "-u", "0", "odoo", *pip_base, "-r", "/dev/stdin"],
                cwd=inst_dir,
                input_text=req_content,
            )
            lines = [
                ln.strip() for ln in req_content.splitlines()
                if ln.strip() and not ln.strip().startswith("#")
            ]
            append_unique_lines(inst_dir / "pip-packages.txt", lines)
            success(f"Requirements from '{actual_file.name}' installed.")
            installed_any = True
        except Exception as e:
            error(f"Pip installation failed for {actual_file.name}: {e}")

    if pkg_specs:
        info(f"Installing Python package(s) '{' '.join(pkg_specs)}' in '{inst_name}'...")
        try:
            exec_flags = compose_exec_flags()
            run_cmd(
                ["docker", "compose", "exec", *exec_flags, "-u", "0", "odoo", *pip_base, *pkg_specs],
                cwd=inst_dir,
            )
            append_unique_lines(inst_dir / "pip-packages.txt", pkg_specs)
            success(f"Python package(s) '{' '.join(pkg_specs)}' installed.")
            installed_any = True
        except Exception as e:
            error(f"Pip installation failed: {e}")

    if installed_any:
        run_cmd(["docker", "compose", "restart", "odoo"], cwd=inst_dir)


def install_apt_packages(inst_name, packages):
    """Installs Debian/Ubuntu system packages inside the instance container via apt."""
    inst_dir = get_instance_dir_or_exit(inst_name)
    pkgs = packages.split() if isinstance(packages, str) else list(packages)
    if not pkgs:
        error("No system package names specified.")
        return
    for pkg in pkgs:
        if not re.match(r"^[a-zA-Z0-9.+_-]+$", pkg):
            error(f"Invalid apt package name: '{pkg}'")
            return

    ensure_service_running(inst_dir, "odoo")
    exec_flags = compose_exec_flags()
    info(f"Installing system package(s) '{' '.join(pkgs)}' in '{inst_name}'...")
    try:
        run_cmd(["docker", "compose", "exec", *exec_flags, "-u", "0", "odoo", "apt-get", "update"], cwd=inst_dir)
        run_cmd(
            ["docker", "compose", "exec", *exec_flags, "-u", "0", "odoo", "apt-get", "install", "-y", "--no-install-recommends", *pkgs],
            cwd=inst_dir,
        )
        append_unique_lines(inst_dir / "apt-packages.txt", pkgs)
        run_cmd(["docker", "compose", "restart", "odoo"], cwd=inst_dir)
        success(f"System package(s) '{' '.join(pkgs)}' installed and tracked in apt-packages.txt.")
    except Exception as e:
        error(f"Apt installation failed: {e}")


def install_requirements(inst_name, req_file=None):
    """Auto-discovers and installs requirements (.txt) files inside an instance."""
    inst_dir = get_instance_dir_or_exit(inst_name)

    if req_file:
        install_pip_packages(inst_name, [req_file])
        return

    found_files = []
    skip_parts = ("data/postgres", "python-libs", ".git", "scratch_")
    for pattern in ("*req*.txt", "requirements.txt", "req.txt"):
        for f in inst_dir.glob(f"**/{pattern}"):
            if f.name in ("pip-packages.txt", "apt-packages.txt"):
                continue
            if f.is_file() and f not in found_files and not any(sp in str(f) for sp in skip_parts):
                found_files.append(f)

    if not found_files:
        warning(f"No requirements files found inside {inst_dir}.")
        return

    info(f"Discovered {len(found_files)} requirements file(s):")
    for f in found_files:
        print(f"  • {f.relative_to(inst_dir)}")

    for f in found_files:
        install_pip_packages(inst_name, [str(f)])


# ==============================================================================
# Database Restoration, Backup & Module Operations
# ==============================================================================
def _terminate_db_connections(inst_dir, db_user, db_name):
    sql = (
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        f"WHERE datname = '{db_name.replace(chr(39), chr(39)*2)}' AND pid <> pg_backend_pid();"
    )
    subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-U", db_user, "-d", "postgres", "-c", sql],
        cwd=inst_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _restore_sql_stream(inst_dir, db_user, db_name, file_handle):
    res = subprocess.run(
        ["docker", "compose", "exec", "-T", "db", "psql", "-U", db_user, "-d", db_name],
        cwd=inst_dir,
        stdin=file_handle,
    )
    if res.returncode != 0:
        raise RuntimeError(f"psql exited with code {res.returncode}")


def restore_database_to_instance(inst_name, backup_path, is_new_install=False, neutralize=False):
    """
    Safely restores a backup (.zip, .sql, .sql.gz, or .dump) into an instance.
    Ensures db is running, stops odoo cleanly, takes a pre-restore safety backup,
    replaces DB and filestore cleanly, and restores ownership once odoo restarts.
    """
    inst_dir = get_instance_dir_or_exit(inst_name)
    backup_file = Path(backup_path)
    if not backup_file.is_file():
        error(f"Backup file {backup_file} not found.")
        return False

    db_name, db_user, _ = get_instance_db_settings(inst_dir, inst_name)

    if not is_new_install:
        warning("Existing database will be completely replaced.")
        confirm = ask(f"Are you sure you want to overwrite database '{db_name}'? (yes/no)", default="no")
        if (confirm or "").lower() != "yes":
            info("Restoration cancelled.")
            return False

        info("Creating safety backup of current database before restoring...")
        backup_instance(inst_name, prefix="safety_pre_restore_")

    info("Restoring database...")
    temp_extract = inst_dir / "scratch_restore"
    temp_extract.mkdir(exist_ok=True)

    try:
        ensure_service_running(inst_dir, "db")
        wait_for_db_ready(inst_dir, db_user=db_user)

        run_cmd(["docker", "compose", "stop", "odoo"], cwd=inst_dir, check=False)
        _terminate_db_connections(inst_dir, db_user, db_name)
        run_cmd(["docker", "compose", "exec", "-T", "db", "dropdb", "-U", db_user, "--if-exists", db_name], cwd=inst_dir)
        run_cmd(["docker", "compose", "exec", "-T", "db", "createdb", "-U", db_user, db_name], cwd=inst_dir)

        fmt = detect_backup_format(backup_file)
        if fmt == "zip":
            with zipfile.ZipFile(backup_file, "r") as z:
                dest_root = temp_extract.resolve()
                for member in z.namelist():
                    member_path = (dest_root / member).resolve()
                    if not (member_path == dest_root or str(member_path).startswith(str(dest_root) + os.sep)):
                        raise ValueError(f"Unsafe path inside ZIP archive: {member}")
                z.extractall(temp_extract)

            sql_file = temp_extract / "dump.sql"
            if sql_file.exists():
                if detect_backup_format(sql_file) == "pg_custom":
                    with open(sql_file, "rb") as f:
                        res = subprocess.run(
                            ["docker", "compose", "exec", "-T", "db", "pg_restore", "--no-owner", "--no-acl", "-U", db_user, "-d", db_name],
                            cwd=inst_dir,
                            stdin=f,
                        )
                        if res.returncode not in (0, 1):
                            raise RuntimeError(f"pg_restore exited with code {res.returncode}")
                else:
                    with open(sql_file, "rb") as f:
                        _restore_sql_stream(inst_dir, db_user, db_name, f)
                success("PostgreSQL dump restored.")
            else:
                raise FileNotFoundError("No dump.sql found inside ZIP archive.")

            filestore_src = temp_extract / "filestore"
            filestore_dest = inst_dir / "filestore" / "filestore" / db_name
            if filestore_dest.exists():
                shutil.rmtree(filestore_dest)
            if filestore_src.exists():
                filestore_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copytree(filestore_src, filestore_dest)
                success("Filestore restored cleanly.")
        elif fmt == "pg_custom":
            with open(backup_file, "rb") as f:
                res = subprocess.run(
                    ["docker", "compose", "exec", "-T", "db", "pg_restore", "--no-owner", "--no-acl", "-U", db_user, "-d", db_name],
                    cwd=inst_dir,
                    stdin=f,
                )
                if res.returncode not in (0, 1):
                    raise RuntimeError(f"pg_restore exited with code {res.returncode}")
            success("Custom PostgreSQL dump restored.")
        elif fmt == "sql.gz":
            with gzip.open(backup_file, "rb") as f:
                _restore_sql_stream(inst_dir, db_user, db_name, f)
            success("Gzipped SQL dump restored.")
        else:
            with open(backup_file, "rb") as f:
                _restore_sql_stream(inst_dir, db_user, db_name, f)
            success("SQL dump restored.")

        run_cmd(["docker", "compose", "up", "-d", "odoo"], cwd=inst_dir)
        fix_instance_permissions(inst_name)

        if neutralize:
            info(f"Neutralizing database '{db_name}' (disabling outgoing mail & crons)...")
            exec_flags = compose_exec_flags()
            res = subprocess.run(
                ["docker", "compose", "exec", *exec_flags, "odoo", "odoo", "neutralize", "-d", db_name],
                cwd=inst_dir,
            )
            if res.returncode == 0:
                success("Database neutralized.")
            else:
                warning("Database neutralization command failed (may not be supported on older Odoo versions).")

        run_cmd(["docker", "compose", "restart", "odoo"], cwd=inst_dir)
        success(f"Database successfully restored to instance '{inst_name}'.")
        return True

    except Exception as e:
        error(f"Restoration failed: {e}")
        return False
    finally:
        if temp_extract.exists():
            shutil.rmtree(temp_extract, ignore_errors=True)


def _run_odoo_module_action(inst_name, modules, flag):
    """Runs -u or -i safely on a running container without port 8069/8072 conflicts."""
    inst_dir = get_instance_dir_or_exit(inst_name)
    try:
        mod_list = validate_module_list(modules)
    except ValueError as e:
        error(str(e))
        return

    db_name, db_user, _ = get_instance_db_settings(inst_dir, inst_name)
    action_label = "Updating" if flag == "-u" else "Installing"
    info(f"{action_label} module(s) '{mod_list}' on '{inst_name}' (DB: {db_name})...")

    try:
        ensure_service_running(inst_dir, "db")
        wait_for_db_ready(inst_dir, db_user=db_user)
        ensure_service_running(inst_dir, "odoo")

        exec_flags = compose_exec_flags()
        run_cmd(
            [
                "docker", "compose", "exec", *exec_flags, "odoo",
                "odoo", flag, mod_list, "-d", db_name,
                "--stop-after-init", "--no-http", "--workers=0", "--max-cron-threads=0",
            ],
            cwd=inst_dir,
        )
        run_cmd(["docker", "compose", "restart", "odoo"], cwd=inst_dir)
        success(f"Module(s) '{mod_list}' {'updated' if flag == '-u' else 'installed'} and Odoo restarted.")
    except Exception as e:
        error(f"Module operation failed: {e}")


def update_modules(inst_name, modules):
    """Updates/upgrades one or more Odoo modules without HTTP port conflicts."""
    _run_odoo_module_action(inst_name, modules, "-u")


def install_modules(inst_name, modules):
    """Installs one or more Odoo modules without HTTP port conflicts."""
    _run_odoo_module_action(inst_name, modules, "-i")


def open_odoo_shell(inst_name):
    """Opens interactive Odoo Python REPL shell without port 8069/8072 conflicts."""
    inst_dir = get_instance_dir_or_exit(inst_name)
    db_name, db_user, _ = get_instance_db_settings(inst_dir, inst_name)
    info(f"Opening interactive Odoo shell for database '{db_name}'...")
    try:
        ensure_service_running(inst_dir, "db")
        wait_for_db_ready(inst_dir, db_user=db_user)
        ensure_service_running(inst_dir, "odoo")
        subprocess.run(
            ["docker", "compose", "exec", "odoo", "odoo", "shell", "-d", db_name, "--no-http", "--workers=0"],
            cwd=inst_dir,
        )
    except KeyboardInterrupt:
        print()


# ==============================================================================
# Instance Lifecycle & Backups
# ==============================================================================
def delete_instance(inst_name):
    """Completely and cleanly deletes an instance."""
    inst_dir = get_instance_dir_or_exit(inst_name)

    warning(f"You are about to PERMANENTLY DELETE instance '{inst_name}'.")
    warning("This will remove all Docker containers, PostgreSQL databases, filestore, and Nginx configurations.")

    confirm_name = ask(f"Type the instance name '{inst_name}' to confirm deletion")
    if confirm_name != inst_name:
        info("Instance name did not match. Deletion aborted.")
        return

    if (ask("Create a safety backup before deletion? (y/n)", default="y") or "n").lower() == "y":
        try:
            backup_instance(inst_name, prefix="pre_delete_")
        except Exception as e:
            warning(f"Safety backup failed: {e}")
            if (ask("Continue deleting without backup? (y/n)", default="n") or "n").lower() != "y":
                info("Deletion aborted.")
                return

    info("Stopping and removing Docker containers, networks, and volumes...")
    run_cmd(["docker", "compose", "down", "-v"], cwd=inst_dir, check=False)

    nginx_conf = NGINX_AVAILABLE_DIR / f"odoo_{inst_name}.conf"
    nginx_link = NGINX_ENABLED_DIR / f"odoo_{inst_name}.conf"
    if nginx_link.is_symlink() or nginx_link.exists():
        nginx_link.unlink()
    if nginx_conf.exists():
        nginx_conf.unlink()
    run_cmd(["nginx", "-t"], check=False)
    run_cmd(["systemctl", "reload", "nginx"], check=False)

    shutil.rmtree(inst_dir, ignore_errors=True)
    success(f"Instance '{inst_name}' completely deleted.")


def backup_instance(inst_name, prefix=""):
    """Generates standalone .zip archive containing dump.sql, filestore/, and manifest.json."""
    inst_dir = get_instance_dir_or_exit(inst_name)
    db_name, db_user, version = get_instance_db_settings(inst_dir, inst_name)

    target_backup_dir = BASE_BACKUPS_DIR / version
    target_backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = time.strftime("%Y%m%d_%H%M%S")
    backup_zip_path = target_backup_dir / f"{prefix}{inst_name}_{timestamp}.zip"
    temp_dir = inst_dir / "temp_backup"
    temp_dir.mkdir(exist_ok=True)

    info(f"Generating backup for '{inst_name}'...")
    try:
        ensure_service_running(inst_dir, "db")
        wait_for_db_ready(inst_dir, db_user=db_user)

        sql_file = temp_dir / "dump.sql"
        with open(sql_file, "wb") as out_f:
            res = subprocess.run(
                ["docker", "compose", "exec", "-T", "db", "pg_dump", "--no-owner", "--no-acl", "-U", db_user, db_name],
                cwd=inst_dir,
                stdout=out_f,
                stderr=subprocess.PIPE,
            )
        if res.returncode != 0:
            raise RuntimeError(f"pg_dump failed: {res.stderr.decode('utf-8', errors='ignore').strip()}")

        manifest = {
            "odoo_version": version,
            "version": version,
            "db_name": db_name,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (temp_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))

        with zipfile.ZipFile(backup_zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(sql_file, arcname="dump.sql")
            z.write(temp_dir / "manifest.json", arcname="manifest.json")

            fs_dir = inst_dir / "filestore" / "filestore" / db_name
            if fs_dir.exists():
                for root, _, files in os.walk(fs_dir):
                    for file in files:
                        full_path = Path(root) / file
                        rel_path = full_path.relative_to(fs_dir)
                        z.write(full_path, arcname=f"filestore/{rel_path}")

        success(f"Backup saved to: {backup_zip_path} ({round(backup_zip_path.stat().st_size / (1024 * 1024), 2)} MB)")
        return backup_zip_path
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def list_instances():
    """Lists all configured Odoo instances with real-time status."""
    print_banner()
    print(f"\n{Colors.BOLD}{Colors.HEADER}=== ACTIVE ODOO INSTANCES ==={Colors.RESET}\n")

    if not BASE_INSTANCES_DIR.exists():
        info("No instances directory found.")
        return

    instances = [d for d in BASE_INSTANCES_DIR.iterdir() if d.is_dir()]
    if not instances:
        info("No instances currently deployed.")
        return

    print(f"{'INSTANCE':<18} {'STATUS':<12} {'EDITION':<12} {'VERSION':<10} {'DOMAIN':<25} {'PORTS'}")
    print("-" * 90)

    for inst in sorted(instances, key=lambda x: x.name):
        env = read_instance_env(inst)
        edition = env.get("EDITION", "Community")
        version = env.get("ODOO_VERSION", "-")
        domain = env.get("DOMAIN", "-")
        http_p = env.get("HTTP_PORT", "-")
        gev_p = env.get("GEVENT_PORT", "-")

        running = get_running_services(inst)
        if "odoo" in running:
            status_color = Colors.GREEN
            status_text = "Running"
        else:
            status_color = Colors.RED
            status_text = "Stopped"

        print(f"{Colors.BOLD}{inst.name:<18}{Colors.RESET} {status_color}{status_text:<12}{Colors.RESET} {edition:<12} {version:<10} {domain:<25} {http_p}/{gev_p}")


def show_instance_info(inst_name, as_json=False):
    """Displays credentials and access information for an instance."""
    inst_dir = get_instance_dir_or_exit(inst_name)
    cred_file = inst_dir / "credentials.json"
    if not cred_file.exists():
        error(f"Credentials file for instance '{inst_name}' not found at {cred_file}.")
        return

    try:
        cred_data = json.loads(cred_file.read_text())
    except PermissionError:
        error(f"Permission denied reading {cred_file}. Run with 'sudo odoo-mgr info {inst_name}'.")
        return
    if as_json:
        print(json.dumps(cred_data, indent=2))
    else:
        print_instance_summary(cred_data)


def print_instance_summary(cred_data):
    """Prints a formatted credentials table."""
    print(f"""
{Colors.GREEN}{Colors.BOLD}================================================================================
          ✓ ODOO INSTANCE READY & ACCESSIBLE
================================================================================{Colors.RESET}
  • {Colors.BOLD}Instance Name{Colors.RESET}       : {Colors.CYAN}{cred_data['instance_name']}{Colors.RESET}
  • {Colors.BOLD}Edition / Version{Colors.RESET}   : {Colors.CYAN}{cred_data['edition']} / Odoo {cred_data['version']}{Colors.RESET}
  • {Colors.BOLD}Public URL{Colors.RESET}          : {Colors.GREEN}{cred_data['url']}{Colors.RESET}
  • {Colors.BOLD}Database Name{Colors.RESET}       : {Colors.CYAN}{cred_data['database_name']}{Colors.RESET}
  • {Colors.BOLD}Admin Master Pass{Colors.RESET}   : {Colors.YELLOW}{cred_data['admin_master_password']}{Colors.RESET}
  • {Colors.BOLD}Database Password{Colors.RESET}   : {Colors.YELLOW}{cred_data['database_password']}{Colors.RESET}
  • {Colors.BOLD}Internal Ports{Colors.RESET}      : {cred_data['internal_http_port']} (HTTP) / {cred_data['internal_gevent_port']} (Chat/Websocket)
  • {Colors.BOLD}Instance Path{Colors.RESET}       : {cred_data['paths']['instance_root']}

{Colors.BOLD}Access & Security Files on Host (Permissions: chmod 600):{Colors.RESET}
  - Credentials Text : {cred_data['paths']['instance_root']}/credentials.txt
  - Credentials JSON : {cred_data['paths']['instance_root']}/credentials.json
================================================================================
""")


# ==============================================================================
# Upstream Sources Update
# ==============================================================================
def update_sources(version=None):
    """Performs fast-forward git pull on central Odoo sources."""
    if not BASE_SOURCES_DIR.exists():
        error(f"Sources directory not found at {BASE_SOURCES_DIR}.")
        return

    if version:
        target = BASE_SOURCES_DIR / version
        if not target.is_dir():
            error(f"Odoo version '{version}' not found in {BASE_SOURCES_DIR}.")
            return
        targets = [target]
    else:
        targets = sorted(d for d in BASE_SOURCES_DIR.iterdir() if d.is_dir())

    if not targets:
        warning(f"No Odoo source directories found in {BASE_SOURCES_DIR}.")
        return

    failures = []
    for v_dir in targets:
        v_name = v_dir.name
        info(f"Updating sources for Odoo {v_name}...")
        for label, repo_dir in (("Community", v_dir / "community"), ("Enterprise", v_dir / "enterprise")):
            if not repo_dir.exists():
                continue
            info(f"Pulling latest changes for {label} {v_name}...")
            try:
                run_cmd(["git", "-c", f"safe.directory={repo_dir}", "pull", "--ff-only"], cwd=repo_dir)
                success(f"{label} {v_name} updated.")
            except Exception as e:
                failures.append(f"{label} {v_name}: {e}")
                warning(f"Failed to update {label} {v_name}: {e}")

    if failures:
        warning("Some source repositories failed to update cleanly.")
    else:
        info("Upstream sources updated. Run 'odoo-mgr restart <instance>' on running instances to load updates.")


# ==============================================================================
# Lifecycle Helper for CLI & Interactive Mode
# ==============================================================================
def lifecycle_action(inst_name, action):
    inst_dir = get_instance_dir_or_exit(inst_name)
    if action == "start":
        run_cmd(["docker", "compose", "up", "-d"], cwd=inst_dir)
    elif action == "stop":
        run_cmd(["docker", "compose", "stop"], cwd=inst_dir)
    elif action == "restart":
        run_cmd(["docker", "compose", "restart"], cwd=inst_dir)
    elif action == "logs":
        try:
            subprocess.run(["docker", "compose", "logs", "-f", "--tail=100"], cwd=inst_dir)
        except KeyboardInterrupt:
            print()


# ==============================================================================
# Main CLI Argument Dispatcher
# ==============================================================================
def build_parser():
    parser = argparse.ArgumentParser(description="Odoo Multi-Instance Docker Manager")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("create", help="Interactive wizard to create a new Odoo instance")
    subparsers.add_parser("list", help="List all deployed Odoo instances")

    info_parser = subparsers.add_parser("info", help="Display instance access credentials")
    info_parser.add_argument("instance", help="Instance name")
    info_parser.add_argument("--json", action="store_true", help="Output in JSON format")

    del_parser = subparsers.add_parser("delete", help="Completely delete an instance")
    del_parser.add_argument("instance", help="Instance name")

    for action in ("start", "stop", "restart", "logs"):
        p = subparsers.add_parser(action, help=f"{action.capitalize()} instance containers")
        p.add_argument("instance", help="Instance name")

    pip_parser = subparsers.add_parser("pip", help="Install Python packages or .txt file")
    pip_parser.add_argument("instance", help="Instance name")
    pip_parser.add_argument("packages", nargs="+", help="Python packages or path to .txt file")

    apt_parser = subparsers.add_parser("apt", help="Install system packages in instance container")
    apt_parser.add_argument("instance", help="Instance name")
    apt_parser.add_argument("packages", nargs="+", help="System package names")

    req_parser = subparsers.add_parser("pip-requirements", help="Auto-discover & install requirements.txt files")
    req_parser.add_argument("instance", help="Instance name")
    req_parser.add_argument("file", nargs="?", default=None, help="Optional specific requirements file")

    perm_parser = subparsers.add_parser("fix-permissions", help="Fix filestore and addon permissions")
    perm_parser.add_argument("instance", help="Instance name")

    for mod_cmd in ("update-module", "upgrade"):
        up_parser = subparsers.add_parser(mod_cmd, help="Update/upgrade one or more Odoo modules on an instance")
        up_parser.add_argument("instance", help="Instance name")
        up_parser.add_argument("modules", nargs="+", help="Module name(s), e.g. sale,account or all")

    in_parser = subparsers.add_parser("install-module", help="Install one or more modules on an instance")
    in_parser.add_argument("instance", help="Instance name")
    in_parser.add_argument("modules", nargs="+", help="Module name(s), e.g. sale,account")

    shell_parser = subparsers.add_parser("shell", help="Open interactive Odoo Python shell")
    shell_parser.add_argument("instance", help="Instance name")

    bak_parser = subparsers.add_parser("backup", help="Create full backup of an instance")
    bak_parser.add_argument("instance", help="Instance name")

    res_parser = subparsers.add_parser("restore-db", help="Restore a backup into an existing instance")
    res_parser.add_argument("instance", help="Instance name")
    res_parser.add_argument("backup_file", help="Path to backup file (.zip/.sql/.sql.gz/.dump)")
    res_parser.add_argument("--neutralize", action="store_true", help="Neutralize DB after restore (Odoo 16+)")

    src_parser = subparsers.add_parser("update-sources", help="Perform git pull on central Odoo sources")
    src_parser.add_argument("--version", help="Specific Odoo version (e.g. 18.0)")

    err_parser = subparsers.add_parser("fix-error-pages", help="Configure branding/theme and sync custom error pages")
    err_parser.add_argument("--theme", choices=("dark", "light"), help="Error pages color theme (dark or light)")
    err_parser.add_argument("--provider", help="Service Provider name shown on error pages")
    err_parser.add_argument("--no-nginx-reload", action="store_true", help="Skip nginx -t and reload")
    subparsers.add_parser("completion", help="Output shell autocompletion script to stdout")
    subparsers.add_parser("install-completion", help="Install shell autocompletion into /etc/bash_completion.d")
    return parser


def run_interactive_menu():
    print_banner()
    menu_choices = [
        "Create New Instance",
        "List All Instances",
        "Show Instance Credentials / Info",
        "Upgrade / Update Odoo Modules",
        "Install Odoo Modules",
        "Open Odoo Shell",
        "Install Python Libraries (pip or requirements.txt)",
        "Install System Libraries (apt)",
        "Auto-Discover & Install All requirements.txt",
        "Fix Permissions (Filestore & Addons)",
        "Backup Instance",
        "Restore Database to Instance",
        "Restart Instance",
        "Stop Instance",
        "Start Instance",
        "Install Shell Autocompletion (Tab Support)",
        "Sync Custom Error Pages",
        "Update Odoo Core Sources (git pull)",
        "Delete Instance",
        "Exit",
    ]
    choice = ask_choice("What would you like to do?", menu_choices, default_idx=1)

    if choice == "Create New Instance":
        create_instance()
    elif choice == "List All Instances":
        list_instances()
    elif choice == "Show Instance Credentials / Info":
        show_instance_info(ask("Enter instance name"))
    elif choice == "Upgrade / Update Odoo Modules":
        update_modules(ask("Enter instance name"), ask("Enter module names to update (e.g. sale,account or all)", default="all"))
    elif choice == "Install Odoo Modules":
        install_modules(ask("Enter instance name"), ask("Enter module names to install"))
    elif choice == "Open Odoo Shell":
        open_odoo_shell(ask("Enter instance name"))
    elif choice == "Install Python Libraries (pip or requirements.txt)":
        install_pip_packages(ask("Enter instance name"), ask("Enter Python libraries or filename (e.g. dropbox or req.txt)"))
    elif choice == "Install System Libraries (apt)":
        install_apt_packages(ask("Enter instance name"), ask("Enter system libraries to install (e.g. build-essential libpq-dev)"))
    elif choice == "Auto-Discover & Install All requirements.txt":
        install_requirements(ask("Enter instance name"))
    elif choice == "Fix Permissions (Filestore & Addons)":
        fix_instance_permissions(ask("Enter instance name"))
    elif choice == "Backup Instance":
        backup_instance(ask("Enter instance name"))
    elif choice == "Restore Database to Instance":
        name = ask("Enter instance name")
        b_path = ask("Enter backup file path")
        neut = (ask("Neutralize database after restore? (y/n)", default="n") or "n").lower() == "y"
        restore_database_to_instance(name, b_path, neutralize=neut)
    elif choice == "Restart Instance":
        lifecycle_action(ask("Enter instance name"), "restart")
    elif choice == "Stop Instance":
        lifecycle_action(ask("Enter instance name"), "stop")
    elif choice == "Start Instance":
        lifecycle_action(ask("Enter instance name"), "start")
    elif choice == "Install Shell Autocompletion (Tab Support)":
        install_completion_script()
    elif choice == "Sync Custom Error Pages":
        branding = prompt_branding_config(load_branding_config())
        ensure_error_pages_installed(service_provider=branding["service_provider"], theme=branding["theme"])
        run_cmd(["nginx", "-t"], check=False)
        run_cmd(["systemctl", "reload", "nginx"], check=False)
        success(
            f"Error pages updated ({branding['service_provider']} / {branding['theme']} theme) "
            "and Nginx reloaded."
        )
    elif choice == "Update Odoo Core Sources (git pull)":
        update_sources()
    elif choice == "Delete Instance":
        delete_instance(ask("Enter instance name to delete"))


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "completion":
        print_completion_script()
        return

    if not args.command:
        require_root()
        run_interactive_menu()
        return

    if args.command not in ("list", "info"):
        require_root()

    if args.command == "create":
        create_instance()
    elif args.command == "list":
        list_instances()
    elif args.command == "info":
        show_instance_info(args.instance, as_json=args.json)
    elif args.command == "delete":
        delete_instance(args.instance)
    elif args.command in ("start", "stop", "restart", "logs"):
        lifecycle_action(args.instance, args.command)
    elif args.command == "pip":
        install_pip_packages(args.instance, args.packages)
    elif args.command == "apt":
        install_apt_packages(args.instance, args.packages)
    elif args.command == "pip-requirements":
        install_requirements(args.instance, args.file)
    elif args.command == "fix-permissions":
        fix_instance_permissions(args.instance)
    elif args.command in ("update-module", "upgrade"):
        update_modules(args.instance, args.modules)
    elif args.command == "install-module":
        install_modules(args.instance, args.modules)
    elif args.command == "shell":
        open_odoo_shell(args.instance)
    elif args.command == "backup":
        backup_instance(args.instance)
    elif args.command == "restore-db":
        restore_database_to_instance(args.instance, args.backup_file, neutralize=args.neutralize)
    elif args.command == "update-sources":
        update_sources(args.version)
    elif args.command == "fix-error-pages":
        if args.theme is None and args.provider is None and sys.stdin.isatty():
            chosen = prompt_branding_config(load_branding_config())
            branding = ensure_error_pages_installed(
                service_provider=chosen["service_provider"],
                theme=chosen["theme"],
            )
        else:
            branding = ensure_error_pages_installed(
                service_provider=args.provider,
                theme=args.theme,
            )
        if not args.no_nginx_reload:
            run_cmd(["nginx", "-t"], check=False)
            run_cmd(["systemctl", "reload", "nginx"], check=False)
        success(
            f"Error pages updated in /var/www/odoo-errors "
            f"({branding['service_provider']} / {branding['theme']} theme)."
        )
    elif args.command == "install-completion":
        install_completion_script()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)
