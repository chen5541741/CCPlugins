#!/usr/bin/env bash
# Notification-only adapter. stdin: hook JSON; argv[1]: codex|claude.
# Never block the host or emit text into its hook output protocol.
set -Eeuo pipefail
case "${OSTYPE:-}" in msys*|cygwin*) export LC_ALL=C.UTF-8 ;; esac
trap 'printf "kook-notify: hook failed; task continues\n" >&2; exit 0' ERR
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
platform="${1:-}"
case "$platform" in codex) label=Codex ;; claude) label='Claude Code' ;; *) exit 0 ;; esac
for dependency in jq curl sha256sum; do
  if ! command -v "$dependency" >/dev/null 2>&1; then
    printf 'kook-notify: missing dependency: %s\n' "$dependency" >&2; exit 0
  fi
done
input="$(cat)"
if ! printf '%s' "$input" | jq -e 'type == "object"' >/dev/null 2>&1; then
  printf 'kook-notify: invalid hook JSON\n' >&2; exit 0
fi
field() { printf '%s' "$input" | jq -r "$1 // empty | select(type == \"string\")" | tr -d '\r'; }
event="$(field '.hook_event_name')"
session="$(field '.session_id')"
turn="$(field '.turn_id')"
cwd="$(field '.cwd')"; cwd="${cwd:-$PWD}"
if command -v cygpath >/dev/null 2>&1; then cwd="$(cygpath -u "$cwd")"; fi
export KOOK_PROJECT_DIR="$cwd"
. "$SCRIPT_DIR/_load_env.sh"
kook_load_env "$SCRIPT_DIR" "$cwd"
[ "${KOOK_NOTIFY:-1}" = 0 ] && exit 0
[ -n "$session" ] || exit 0
case "$event" in UserPromptSubmit|Stop|Notification|PermissionRequest|PreToolUse|PostToolUse|Interrupt) ;; *) exit 0 ;; esac
tool="$(field '.tool_name')"
# Do not collapse native Codex turns into session-only state.
if [ "$platform" = codex ] && [ -z "$turn" ]; then exit 0; fi
digest() { sha256sum | cut -d ' ' -f 1; }
key="$(printf '%s\n%s\n%s' "$platform" "$session" "$turn" | digest)"
state_dir="${KOOK_STATE_DIR:-${HOME}/.cache/kook-notify/state}"
mkdir -p "$state_dir"
if [ "$event" = UserPromptSubmit ]; then
  find "$state_dir" -maxdepth 1 -type f \( -name '*.json' -o -name '*.cancel' \) -mtime +7 -delete
fi
if [ "$event" = Interrupt ]; then : > "$state_dir/$key.cancel"; exit 0; fi
if [ -f "$state_dir/$key.cancel" ]; then exit 0; fi
state_file="$state_dir/$key.json"
lock="$state_dir/$key.lock"
locked=0
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  if mkdir "$lock" 2>/dev/null; then locked=1; break; fi
  find "$lock" -maxdepth 0 -type d -mmin +1 -empty -delete 2>/dev/null || true
  sleep 0.1
done
if [ "$locked" = 0 ]; then printf 'kook-notify: state busy; skipped event\n' >&2; exit 0; fi
trap 'rm -f -- "$state_file.tmp.$$"; if [ "$locked" = 1 ]; then rmdir -- "$lock" 2>/dev/null || true; fi' EXIT
state='{"start":null,"closed":false,"sent":[],"pending":null,"generation":0}'
if [ -f "$state_file" ]; then state="$(cat "$state_file")"; fi
save() { printf '%s\n' "$state" > "$state_file.tmp.$$"; mv -f -- "$state_file.tmp.$$" "$state_file"; }
now="$(date +%s)"
if [ "$event" = UserPromptSubmit ]; then
  if [ "$platform" = claude ]; then
    state='{"start":null,"closed":false,"sent":[],"pending":null,"generation":0}'
  fi
  state="$(printf '%s' "$state" | jq -c --argjson now "$now" '.start = (.start // $now)')"
  save; exit 0
fi
if [ "$event" = PostToolUse ]; then
  pending_tool="$(printf '%s' "$state" | jq -r '.pending.tool // empty' | tr -d '\r')"
  pending_id="$(printf '%s' "$state" | jq -r '.pending.id // empty' | tr -d '\r')"
  request_id="$(field '.tool_use_id')"
  if [ "$pending_tool" = "$tool" ] && { [ -z "$pending_id" ] || [ "$pending_id" = "$request_id" ]; }; then
    state="$(printf '%s' "$state" | jq -c '.pending=null | .generation += 1')"
    save
  fi
  exit 0
fi
closed="$(printf '%s' "$state" | jq -r '.closed' | tr -d '\r')"
if [ "$closed" = true ] && [ "$event" != Notification ]; then exit 0; fi
call_signature="$(printf '%s' "$input" | jq -cS '{tool:.tool_name,input:(.tool_input.command // .tool_input)}' | digest)"
if [ "$event" = PreToolUse ] && [ "$tool" != request_user_input ] && [ "$tool" != AskUserQuestion ]; then
  # PermissionRequest omits tool_use_id in Codex 0.154.0. Associate the preceding
  # call when possible, including a new attempt after a declined approval.
  request_id="$(field '.tool_use_id')"
  state="$(printf '%s' "$state" | jq -c --arg signature "$call_signature" --arg id "$request_id" '.calls[$signature]=$id')"
  save; exit 0
fi
project="${cwd%/}"; project="${project##*/}"; project="${project##*\\}"
message="${KOOK_NOTIFY_DIY:+[${KOOK_NOTIFY_DIY}]}[${project}] ${label}"
notice_key=""; extra=""
case "$event" in
  Stop)
    state="$(printf '%s' "$state" | jq -c '.closed=true | .pending=null')"
    save
    if [ "$platform" = codex ] && [ "${KOOK_NOTIFY_QUESTIONS:-1}" != 0 ] &&
       printf '%s' "$input" | jq -r '.last_assistant_message // "" | select(type == "string")' |
       jq -Rse "$(cat "$SCRIPT_DIR/_question.jq")" >/dev/null; then
      extra='可能需要你回答'
    else
      threshold="${KOOK_NOTIFY_THRESHOLD:-60}"
      if ! [[ "$threshold" =~ ^[0-9]{1,9}$ ]]; then
        printf 'kook-notify: KOOK_NOTIFY_THRESHOLD must be a nonnegative integer\n' >&2; exit 0
      fi
      threshold=$((10#$threshold))
      start="$(printf '%s' "$state" | jq -r '.start // empty' | tr -d '\r')"
      [[ "$start" =~ ^[0-9]+$ ]] || exit 0
      elapsed=$((now - start))
      [ "$elapsed" -ge "$threshold" ] || exit 0
      extra="本轮结束 · $((elapsed / 60))m$((elapsed % 60))s"
    fi
    notice_key=stop
    ;;
  Notification|PermissionRequest|PreToolUse)
    case "$event" in
      Notification) extra='需要你的注意' ;;
      PermissionRequest) extra="需要权限审批${tool:+ · ${tool}}" ;;
      PreToolUse) extra='需要你回答' ;;
    esac
    request_id="$(field '.tool_use_id')"
    if [ "$event" = PermissionRequest ] && [ -z "$request_id" ]; then
      request_id="$(printf '%s' "$state" | jq -r --arg signature "$call_signature" '.calls[$signature] // empty' | tr -d '\r')"
    fi
    if [ -n "$request_id" ]; then
      notice_key="$(printf '%s\n%s' "$event" "$request_id" | digest)"
    else
      generation="$(printf '%s' "$state" | jq -r '.generation' | tr -d '\r')"
      signature="$(printf '%s' "$input" | jq -cS '{tool_name,tool_input,notification_type,message}')"
      notice_key="$(printf '%s\n%s\n%s' "$event" "$generation" "$signature" | digest)"
    fi
    # Claude Notification is session-scoped (including idle_prompt after Stop).
    # It has no reliable request/resolution pair, so preserve its original delivery.
    if [ "$event" != Notification ] && printf '%s' "$state" | jq -e --arg key "$notice_key" '.sent | index($key) != null' >/dev/null; then exit 0; fi
    state="$(printf '%s' "$state" | jq -c --arg tool "$tool" --arg id "$request_id" '.pending={tool:$tool,id:$id}')"
    ;;
esac
message="$message $extra · 会话 ${session:0:8}"
if [ "$platform" = claude ]; then
  . "$SCRIPT_DIR/_session_title.sh"
  title="$(kook_session_title "$(field '.transcript_path')")"
  if [ -n "$title" ]; then message="${message}"$'\n'"📝 ${title}"; fi
fi
# Claim before delivery: do not retry automatically after an ambiguous HTTP result.
if [ "$event" != Notification ]; then
  state="$(printf '%s' "$state" | jq -c --arg key "$notice_key" '.sent += [$key]')"
fi
save
rmdir -- "$lock"
locked=0
[ -f "$state_dir/$key.cancel" ] && exit 0
if ! bash "$SCRIPT_DIR/push.sh" "$message" >/dev/null 2>/dev/null; then
  printf 'kook-notify: delivery failed; check configuration, network and KOOK access\n' >&2
fi
exit 0
