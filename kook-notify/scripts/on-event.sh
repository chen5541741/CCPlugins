#!/usr/bin/env bash
# Notification-only adapter. stdin: hook JSON; argv[1]: codex|claude|antigravity.
# Never block the host or emit unexpected text into its hook output protocol.
set -Eeuo pipefail
case "${OSTYPE:-}" in msys*|cygwin*) export LC_ALL=C.UTF-8 ;; esac
platform="${1:-}"
case "$platform" in
  codex) label=Codex ;;
  claude) label='Claude Code' ;;
  antigravity) label=Antigravity ;;
  *) exit 0 ;;
esac
state_file=""
lock=""
locked=0
cleanup() {
  [ -n "$state_file" ] && rm -f -- "$state_file.tmp.$$"
  if [ "$locked" = 1 ] && [ -n "$lock" ]; then rmdir -- "$lock" 2>/dev/null || true; fi
  if [ "$platform" = antigravity ]; then printf '{}\n'; fi
}
trap cleanup EXIT
trap 'printf "kook-notify: hook failed; task continues\n" >&2; exit 0' ERR
umask 077
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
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
digest() { sha256sum | cut -d ' ' -f 1; }

root_session=""
turn=""
tool=""
request_id=""
transcript_path=""
termination_reason=""
execution_num="0"
continuation_active="false"
fully_idle="true"
last_user_input_hash=""
is_subagent=0
subagent_name=""
agy_conv_json=""

if [ "$platform" = antigravity ]; then
  event="$(field '.hookEventName')"
  case "$event" in PreInvocation|PreToolUse|PostToolUse|Stop) ;; *) exit 0 ;; esac
  if [ "$event" = PreInvocation ]; then
    # PreInvocation fires before every model call in a turn; only record turn start.
    invocation_num="$(printf '%s' "$input" | jq -r 'if (.invocationNum // 0 | type) == "number" then (.invocationNum // 0 | floor | tostring) else "" end' | tr -d '\r')"
    [ "$invocation_num" = 0 ] || exit 0
  fi
  session="$(field '.conversationId')"
  root_session="$(field '.rootConversationId')"
  cwd="$(field '.cwd')"
  if [ -z "$cwd" ]; then cwd="$(field '.workspacePaths[0]')"; fi
  tool="$(field '.toolCall.name')"
  request_id="$(field '.toolCall.id')"
  transcript_path="$(field '.transcriptPath')"
  case "$transcript_path" in "~/"*) transcript_path="${HOME}/${transcript_path#~/}" ;; esac
  if [ "$event" = PreInvocation ]; then
    last_user_input="$(field '.lastUserInput')"
    if [ -n "$last_user_input" ]; then
      last_user_input_hash="$(printf '%s' "$last_user_input" | digest)"
    fi
  elif [ "$event" = Stop ]; then
    termination_reason="$(field '.terminationReason')"
    execution_num="$(printf '%s' "$input" | jq -r 'if (.executionNum // 0 | type) == "number" then (.executionNum // 0 | floor | tostring) else "0" end' | tr -d '\r')"
    continuation_active="$(printf '%s' "$input" | jq -r 'if .continuationActive == true then "true" else "false" end' | tr -d '\r')"
    fully_idle="$(printf '%s' "$input" | jq -r 'if .fullyIdle == false then "false" else "true" end' | tr -d '\r')"
  fi
else
  event="$(field '.hook_event_name')"
  case "$event" in UserPromptSubmit|Stop|Notification|PermissionRequest|PreToolUse|PostToolUse|Interrupt) ;; *) exit 0 ;; esac
  session="$(field '.session_id')"
  turn="$(field '.turn_id')"
  cwd="$(field '.cwd')"; cwd="${cwd:-$PWD}"
  tool="$(field '.tool_name')"
  request_id="$(field '.tool_use_id')"
  transcript_path="$(field '.transcript_path')"
fi

if command -v cygpath >/dev/null 2>&1; then
  [ -n "$cwd" ] && cwd="$(cygpath -u "$cwd")"
  [ -n "$transcript_path" ] && transcript_path="$(cygpath -u "$transcript_path")"
fi
export KOOK_PROJECT_DIR="$cwd"
. "$SCRIPT_DIR/_load_env.sh"
kook_load_env "$SCRIPT_DIR" "$cwd"
[ "${KOOK_NOTIFY:-1}" = 0 ] && exit 0
[ -n "$session" ] || exit 0
# Do not collapse native Codex turns into session-only state.
if [ "$platform" = codex ] && [ -z "$turn" ]; then exit 0; fi

subagent_mode="${KOOK_NOTIFY_SUBAGENT:-skip}"
case "$subagent_mode" in
  skip|tag|off) ;;
  *)
    printf 'kook-notify: KOOK_NOTIFY_SUBAGENT must be skip, tag, or off; defaulting to skip\n' >&2
    subagent_mode=skip
    ;;
esac

# Detect whether the current session is a subagent across all supported hosts.
if [ "$platform" = antigravity ]; then
  if [ -n "$root_session" ] && [ "$root_session" != "$session" ]; then
    is_subagent=1
  elif [ -n "${ANTIGRAVITY_ROOT_CONVERSATION_ID:-}" ] && [ "$ANTIGRAVITY_ROOT_CONVERSATION_ID" != "$session" ]; then
    is_subagent=1
  elif [ -z "$root_session" ] && [ -n "${ANTIGRAVITY_LS_ADDRESS:-}" ] && [ -n "${ANTIGRAVITY_CSRF_TOKEN:-}" ]; then
    . "$SCRIPT_DIR/_session_title.sh"
    agy_conv_json="$(kook_antigravity_conversation "$session")"
    if [ -n "$agy_conv_json" ]; then
      agy_parent="$(printf '%s' "$agy_conv_json" | jq -r '.metadata.parentConversationId // empty | select(type == "string")' 2>/dev/null | tr -d '\r' || true)"
      agy_root="$(printf '%s' "$agy_conv_json" | jq -r '.metadata.rootConversationId // empty | select(type == "string")' 2>/dev/null | tr -d '\r' || true)"
      if [ -n "$agy_parent" ] || { [ -n "$agy_root" ] && [ "$agy_root" != "$session" ]; }; then
        is_subagent=1
      fi
    fi
  fi
elif [ "$platform" = codex ]; then
  if printf '%s' "$input" | jq -e '(.is_subagent == true) or ((.parent_session_id // .parent_thread_id // .agent_id // "") | (type == "string" and length > 0))' >/dev/null 2>&1; then
    is_subagent=1
    subagent_name="$(printf '%s' "$input" | jq -r '(.agent_nickname // .agent_role // .agent_type // ((.agent_path // "") | if type == "string" and length > 0 then split("/") | last else empty end)) // empty | select(type == "string")' | tr -d '\r\n')"
  elif [ -n "$transcript_path" ] && [ -f "$transcript_path" ]; then
    meta_line="$(head -n 1 -- "$transcript_path" 2>/dev/null || true)"
    if [ -n "$meta_line" ] && printf '%s' "$meta_line" | jq -e '.type == "session_meta" and (((.payload.source | type) == "object" and (.payload.source | has("subagent"))) or ((.payload.parent_thread_id // "") | (type == "string" and length > 0)))' >/dev/null 2>&1; then
      is_subagent=1
      subagent_name="$(printf '%s' "$meta_line" | jq -r '(.payload.agent_nickname // .payload.source.subagent.thread_spawn.agent_nickname // .payload.agent_role // .payload.source.subagent.thread_spawn.agent_role // ((.payload.agent_path // .payload.source.subagent.thread_spawn.agent_path // "") | if type == "string" and length > 0 then split("/") | last else empty end)) // empty | select(type == "string")' 2>/dev/null | tr -d '\r\n' || true)"
    fi
  fi
elif [ "$platform" = claude ]; then
  if printf '%s' "$input" | jq -e '((.agent_id // .agent_transcript_path // "") | (type == "string" and length > 0))' >/dev/null 2>&1; then
    is_subagent=1
    subagent_name="$(field '.agent_type')"
  fi
fi

if [ "$is_subagent" = 1 ]; then
  [ "$subagent_mode" = off ] && exit 0
  if [ "$subagent_mode" = skip ]; then
    case "$event" in
      UserPromptSubmit|PreInvocation) exit 0 ;;
      Stop)
        # In skip mode, suppress normal subagent completion and plain-text questions;
        # still surface Antigravity abnormal terminations (ERROR / MAX_* / hook kill).
        if [ "$platform" != antigravity ]; then exit 0; fi
        case "$termination_reason" in
          ""|NO_TOOL_CALL|TERMINAL_STEP_TYPE|INJECTED_RESPONSE|USER_CANCELED) exit 0 ;;
        esac
        ;;
    esac
  fi
fi

key="$(printf '%s\n%s\n%s' "$platform" "$session" "$turn" | digest)"
state_dir="${KOOK_STATE_DIR:-${HOME}/.cache/kook-notify/state}"
mkdir -p "$state_dir"
if [ "$event" = UserPromptSubmit ] || [ "$event" = PreInvocation ]; then
  find "$state_dir" -maxdepth 1 -type f \( -name '*.json' -o -name '*.cancel' \) -mtime +7 -delete
fi
if [ "$event" = Interrupt ]; then : > "$state_dir/$key.cancel"; exit 0; fi
if [ -f "$state_dir/$key.cancel" ]; then exit 0; fi
state_file="$state_dir/$key.json"
lock="$state_dir/$key.lock"
for attempt in 1 2 3 4 5 6 7 8 9 10; do
  if mkdir "$lock" 2>/dev/null; then locked=1; break; fi
  find "$lock" -maxdepth 0 -type d -mmin +1 -empty -delete 2>/dev/null || true
  sleep 0.1
done
if [ "$locked" = 0 ]; then printf 'kook-notify: state busy; skipped event\n' >&2; exit 0; fi
state='{"start":null,"closed":false,"waiting_bg":false,"prompt_hash":"","sent":[],"pending":null,"generation":0}'
if [ -f "$state_file" ]; then state="$(cat "$state_file")"; fi
save() { printf '%s\n' "$state" > "$state_file.tmp.$$"; mv -f -- "$state_file.tmp.$$" "$state_file"; }
now="$(date +%s)"
if [ "$event" = UserPromptSubmit ] || [ "$event" = PreInvocation ]; then
  if [ "$platform" = claude ]; then
    state='{"start":null,"closed":false,"waiting_bg":false,"prompt_hash":"","sent":[],"pending":null,"generation":0}'
  elif [ "$platform" = antigravity ]; then
    prev_closed="$(printf '%s' "$state" | jq -r '.closed // false' | tr -d '\r')"
    prev_waiting="$(printf '%s' "$state" | jq -r '.waiting_bg // false' | tr -d '\r')"
    prev_prompt="$(printf '%s' "$state" | jq -r '.prompt_hash // ""' | tr -d '\r')"
    # Preserve the turn start clock when waking up from background tasks/subagents
    # for the same user prompt; reset cleanly on a new turn or new user prompt.
    if [ "$prev_waiting" = true ] && [ "$prev_closed" != true ] && { [ -z "$last_user_input_hash" ] || [ -z "$prev_prompt" ] || [ "$last_user_input_hash" = "$prev_prompt" ]; }; then
      state="$(printf '%s' "$state" | jq -c --argjson now "$now" '.waiting_bg=false | .start=(.start // $now)')"
    else
      state="$(jq -cn --argjson now "$now" --arg ph "$last_user_input_hash" '{start:$now,closed:false,waiting_bg:false,prompt_hash:$ph,sent:[],pending:null,generation:0}')"
    fi
    save; exit 0
  fi
  state="$(printf '%s' "$state" | jq -c --argjson now "$now" '.start = (.start // $now)')"
  save; exit 0
fi
if [ "$event" = PostToolUse ]; then
  pending_tool="$(printf '%s' "$state" | jq -r '.pending.tool // empty' | tr -d '\r')"
  pending_id="$(printf '%s' "$state" | jq -r '.pending.id // empty' | tr -d '\r')"
  if [ "$pending_tool" = "$tool" ] && { [ -z "$pending_id" ] || [ "$pending_id" = "$request_id" ]; }; then
    state="$(printf '%s' "$state" | jq -c '.pending=null | .generation += 1')"
    save
  fi
  exit 0
fi
closed="$(printf '%s' "$state" | jq -r '.closed' | tr -d '\r')"
if [ "$closed" = true ] && [ "$event" != Notification ]; then
  if ! { [ "$platform" = antigravity ] && [ "$event" = Stop ] && [ "$continuation_active" = true ]; }; then
    exit 0
  fi
fi
call_signature="$(printf '%s' "$input" | jq -cS '{tool:.tool_name,input:(.tool_input.command // .tool_input)}' | digest)"
if [ "$event" = PreToolUse ] && [ "$tool" != request_user_input ] && [ "$tool" != AskUserQuestion ] && [ "$tool" != ask_question ]; then
  if [ "$platform" = antigravity ]; then exit 0; fi
  # PermissionRequest omits tool_use_id in Codex 0.154.0. Associate the preceding
  # call when possible, including a new attempt after a declined approval.
  state="$(printf '%s' "$state" | jq -c --arg signature "$call_signature" --arg id "$request_id" '.calls[$signature]=$id')"
  save; exit 0
fi

antigravity_last_message() {
  local path="${1:-}" full=""
  [ -n "$path" ] || return 0
  if [ "${path##*/}" = "transcript.jsonl" ]; then
    full="${path%/*}/transcript_full.jsonl"
    if [ -f "$full" ]; then path="$full"; fi
  fi
  [ -f "$path" ] || return 0
  jq -rn 'reduce inputs as $e ("";
    if $e.type == "USER_INPUT" then ""
    elif $e.type == "PLANNER_RESPONSE" and ($e.content | type) == "string" and ($e.content | length) > 0 then $e.content
    else . end)' < "$path" 2>/dev/null || return 0
}

project=""
if [ -n "$cwd" ]; then
  project="${cwd%/}"; project="${project##*/}"; project="${project##*\\}"
fi
subagent_tag=""
if [ "$is_subagent" = 1 ]; then
  subagent_tag=" [Subagent${subagent_name:+: ${subagent_name}}]"
fi
message="${KOOK_NOTIFY_DIY:+[${KOOK_NOTIFY_DIY}]}${project:+[${project}]} ${label}${subagent_tag}"
message="${message# }"
notice_key=""; extra=""
case "$event" in
  Stop)
    if [ "$platform" = antigravity ]; then
      notice_key="stop:${execution_num}"
      if printf '%s' "$state" | jq -e --arg key "$notice_key" '.sent | index($key) != null' >/dev/null; then exit 0; fi
    else
      notice_key=stop
    fi
    if [ "$platform" = antigravity ]; then
      case "$termination_reason" in
        USER_CANCELED)
          state="$(printf '%s' "$state" | jq -c '.closed=true | .waiting_bg=false | .pending=null')"
          save; exit 0
          ;;
        ERROR) extra='异常中断 · 执行出错' ;;
        MAX_INVOCATIONS) extra='异常中断 · 达到最大调用次数' ;;
        MAX_FORCED_INVOCATIONS) extra='异常中断 · 达到最大续行次数' ;;
        MAX_TOKEN_BUDGET_EXCEEDED) extra='异常中断 · 超出 Token 预算' ;;
        TERMINAL_CUSTOM_HOOK) extra='异常中断 · 被 Hook 终止' ;;
        ""|NO_TOOL_CALL|TERMINAL_STEP_TYPE|INJECTED_RESPONSE) ;;
        *) extra="异常中断 · ${termination_reason}" ;;
      esac
    fi
    if [ -n "$extra" ]; then
      state="$(printf '%s' "$state" | jq -c '.closed=true | .waiting_bg=false | .pending=null')"
      save
    else
      last_msg=""
      if [ "$platform" = codex ] && [ "${KOOK_NOTIFY_QUESTIONS:-1}" != 0 ]; then
        last_msg="$(printf '%s' "$input" | jq -r '.last_assistant_message // "" | select(type == "string")')"
      elif [ "$platform" = antigravity ] && [ "${KOOK_NOTIFY_QUESTIONS:-1}" != 0 ]; then
        last_msg="$(antigravity_last_message "$transcript_path")"
      fi
      if [ -n "$last_msg" ] && printf '%s' "$last_msg" | jq -Rse "$(cat "$SCRIPT_DIR/_question.jq")" >/dev/null; then
        extra='可能需要你回答'
        if [ "$platform" = antigravity ] && [ "$fully_idle" = false ]; then
          # Waiting on background work/subagents while asking the user: keep turn open
          # so final completion still fires when fullyIdle becomes true.
          notice_key="stop-bg-q:$(printf '%s' "$last_msg" | digest)"
          if printf '%s' "$state" | jq -e --arg key "$notice_key" '.sent | index($key) != null' >/dev/null; then exit 0; fi
          state="$(printf '%s' "$state" | jq -c '.waiting_bg=true | .pending=null')"
          save
        else
          state="$(printf '%s' "$state" | jq -c '.closed=true | .waiting_bg=false | .pending=null')"
          save
        fi
      elif [ "$platform" = antigravity ] && [ "$fully_idle" = false ]; then
        # Main session paused waiting for background tasks or subagents; do not push
        # an intermediate completion alert and preserve the turn start clock.
        state="$(printf '%s' "$state" | jq -c '.waiting_bg=true | .pending=null')"
        save; exit 0
      else
        state="$(printf '%s' "$state" | jq -c '.closed=true | .waiting_bg=false | .pending=null')"
        save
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
    fi
    ;;
  Notification|PermissionRequest|PreToolUse)
    case "$event" in
      Notification) extra='需要你的注意' ;;
      PermissionRequest) extra="需要权限审批${tool:+ · ${tool}}" ;;
      PreToolUse) extra='需要你回答' ;;
    esac
    if [ "$event" = PermissionRequest ] && [ -z "$request_id" ]; then
      request_id="$(printf '%s' "$state" | jq -r --arg signature "$call_signature" '.calls[$signature] // empty' | tr -d '\r')"
    fi
    if [ -n "$request_id" ]; then
      notice_key="$(printf '%s\n%s' "$event" "$request_id" | digest)"
    else
      generation="$(printf '%s' "$state" | jq -r '.generation' | tr -d '\r')"
      signature="$(printf '%s' "$input" | jq -cS '{tool_name:(.tool_name // .toolCall.name),tool_input:(.tool_input // .toolCall.args),notification_type,message}')"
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
  title="$(kook_session_title "$transcript_path")"
  if [ -n "$title" ]; then message="${message}"$'\n'"📝 ${title}"; fi
elif [ "$platform" = antigravity ]; then
  . "$SCRIPT_DIR/_session_title.sh"
  title="$(kook_antigravity_title "$session" "$agy_conv_json")"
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
