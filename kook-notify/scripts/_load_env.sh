#!/usr/bin/env bash
# Parse data, never execute dotenv as shell code.
_kook_load_env_file() {
  local file="$1" line key val
  [ -f "$file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^[[:space:]]*(KOOK_[A-Z0-9_]+)[[:space:]]*=(.*)$ ]] || continue
    key="${BASH_REMATCH[1]}"; val="${BASH_REMATCH[2]}"
    case "$key" in
      KOOK_BOT_TOKEN|KOOK_TARGET_TYPE|KOOK_TARGET_ID|KOOK_NOTIFY|KOOK_NOTIFY_THRESHOLD|KOOK_NOTIFY_DIY|KOOK_NOTIFY_QUESTIONS|KOOK_NOTIFY_SUBAGENT) ;;
      *) continue ;;
    esac
    val="${val#"${val%%[![:space:]]*}"}"
    case "$val" in
      \"*) val="${val#\"}"; val="${val%%\"*}" ;;
      \'*) val="${val#\'}"; val="${val%%\'*}" ;;
      *) val="${val%%[[:space:]]\#*}" ;;
    esac
    val="${val%"${val##*[![:space:]]}"}"
    if [ "${!key+x}" != x ]; then export "$key=$val"; fi
  done < "$file"
}

kook_load_env() {
  local script_dir="${1:-}" project_dir f
  if [ $# -ge 2 ]; then
    project_dir="$2"
  else
    project_dir="${KOOK_PROJECT_DIR:-${PWD:-}}"
  fi
  if [ -z "$script_dir" ]; then script_dir="$(cd "$(dirname "${BASH_SOURCE[1]}")" && pwd)"; fi
  local -a candidates=()
  [ -n "${KOOK_DOTENV:-}" ] && candidates+=("$KOOK_DOTENV")
  [ -n "$project_dir" ] && candidates+=("$project_dir/.env")
  [ -n "${CLAUDE_PROJECT_DIR:-}" ] && candidates+=("$CLAUDE_PROJECT_DIR/.env")
  candidates+=("${HOME}/.config/kook-notify/.env")
  [ -n "${CLAUDE_PLUGIN_ROOT:-}" ] && candidates+=("$CLAUDE_PLUGIN_ROOT/.env")
  [ -n "${PLUGIN_ROOT:-}" ] && candidates+=("$PLUGIN_ROOT/.env")
  candidates+=("$script_dir/.env" "$script_dir/../.env")
  for f in "${candidates[@]}"; do _kook_load_env_file "$f"; done
}
