#!/usr/bin/env bash
# ==============================================================================
# Bash / Zsh Completion for odoo-mgr
# Multi-Instance Docker Deployment & Management Suite
# ==============================================================================

# Helper to discover all deployed instance names
_odoo_get_instances() {
    local base_dir="${ODOO_INSTANCES_DIR:-/opt/odoo-instances}"
    if [[ -d "$base_dir" ]]; then
        for d in "$base_dir"/*; do
            [[ -d "$d" ]] && basename "$d"
        done
    fi
}

_odoo_mgr_completion() {
    local cur prev words cword
    if type _init_completion &>/dev/null; then
        _init_completion || return
    else
        COMPREPLY=()
        cur="${COMP_WORDS[COMP_CWORD]}"
        prev="${COMP_WORDS[COMP_CWORD-1]}"
        words=("${COMP_WORDS[@]}")
        cword=$COMP_CWORD
    fi

    local commands="create list info delete start stop restart logs pip apt pip-requirements fix-permissions upgrade update-module install-module shell backup restore-db update-sources fix-error-pages completion install-completion"

    # 1. Complete subcommands at first argument
    if [[ $cword -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands}" -- "$cur") )
        return 0
    fi

    local command="${words[1]}"

    # 2. Complete instance name for instance-targeted commands
    case "$command" in
        info|delete|start|stop|restart|logs|apt|fix-permissions|upgrade|update-module|install-module|shell|backup)
            if [[ $cword -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "$(_odoo_get_instances)" -- "$cur") )
                return 0
            fi
            ;;
        pip)
            if [[ $cword -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "$(_odoo_get_instances)" -- "$cur") )
                return 0
            elif [[ $cword -ge 3 ]]; then
                # Complete file paths if user is specifying requirements.txt or local file
                if type _filedir &>/dev/null; then
                    _filedir
                else
                    COMPREPLY=( $(compgen -f -- "$cur") )
                fi
                return 0
            fi
            ;;
        pip-requirements)
            if [[ $cword -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "$(_odoo_get_instances)" -- "$cur") )
                return 0
            elif [[ $cword -eq 3 ]]; then
                if type _filedir &>/dev/null; then
                    _filedir txt
                else
                    COMPREPLY=( $(compgen -f -X '!*.txt' -- "$cur") )
                fi
                return 0
            fi
            ;;
        restore-db)
            if [[ $cword -eq 2 ]]; then
                COMPREPLY=( $(compgen -W "$(_odoo_get_instances)" -- "$cur") )
                return 0
            elif [[ "$cur" == -* ]]; then
                COMPREPLY=( $(compgen -W "--neutralize" -- "$cur") )
                return 0
            elif [[ $cword -eq 3 ]]; then
                if type _filedir &>/dev/null; then
                    _filedir
                else
                    COMPREPLY=( $(compgen -f -- "$cur") )
                fi
                return 0
            fi
            ;;
        update-sources)
            if [[ "$cur" == -* ]]; then
                COMPREPLY=( $(compgen -W "--version" -- "$cur") )
                return 0
            fi
            ;;
        fix-error-pages)
            if [[ "$prev" == "--theme" ]]; then
                COMPREPLY=( $(compgen -W "dark light" -- "$cur") )
                return 0
            elif [[ "$cur" == -* ]]; then
                COMPREPLY=( $(compgen -W "--theme --provider --no-nginx-reload" -- "$cur") )
                return 0
            fi
            ;;
    esac
}

# Register completion for both global command and local invocation
complete -F _odoo_mgr_completion odoo-mgr
complete -F _odoo_mgr_completion odoo_mgr.py
complete -F _odoo_mgr_completion ./odoo_mgr.py
