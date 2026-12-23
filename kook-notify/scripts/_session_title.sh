#!/usr/bin/env bash
# 仅供 source。提供 kook_session_title：从 Claude Code transcript 提取
# 最后一条 `ai-title` 记录（即 /status 里显示的 "Session name"）。
#
# 用法：
#   . "$SCRIPT_DIR/_session_title.sh"
#   title="$(kook_session_title "$transcript_path")"
#
# 输入：transcript_path —— hook input JSON 中的 .transcript_path 字段
# 输出：title 字符串到 stdout；找不到 / 文件不存在 / jq 失败时输出空串
# 不会失败退出：调用方按"是否非空"判断。

kook_session_title() {
  local path="${1:-}"
  [ -n "$path" ] || return 0
  [ -f "$path" ] || return 0

  # jsonl 默认 jq 按行处理：select 不匹配则该行无输出，匹配则输出 aiTitle。
  # tail -n1 取最后一条（也即最新生成的 title，Claude Code 可能多次重写）。
  # tr -d '\r' 兜底 jq.exe stdout 的 Windows text mode CRLF。
  jq -r 'select(.type=="ai-title") | .aiTitle // empty' < "$path" 2>/dev/null \
    | tail -n1 \
    | tr -d '\r' || return 0
}

# 查询 Antigravity 本地 Language Server 会话元信息（返回原始 JSON，失败输出空串）。
kook_antigravity_conversation() {
  local conversation_id="${1:-}"
  [ -n "$conversation_id" ] || return 0
  [ -n "${ANTIGRAVITY_LS_ADDRESS:-}" ] || return 0
  [ -n "${ANTIGRAVITY_CSRF_TOKEN:-}" ] || return 0
  jq -cn --arg id "$conversation_id" '{conversationId:$id}' \
    | curl --fail --silent --max-time 1 \
        -X POST "http://${ANTIGRAVITY_LS_ADDRESS}/product.v1.ConversationService/GetConversation" \
        -H "Content-Type: application/json" \
        -H "Connect-Protocol-Version: 1" \
        -H "x-antigravity-csrf-token: ${ANTIGRAVITY_CSRF_TOKEN}" \
        --data-binary @- 2>/dev/null || return 0
}

# 从 Antigravity 本地 Language Server 查询会话标题（仅取 annotations.title，
# 不回退到包含原始用户 prompt 的 state.summary）。支持传入已缓存的 JSON。
kook_antigravity_title() {
  local conversation_id="${1:-}" resp="${2:-}"
  if [ -z "$resp" ]; then
    resp="$(kook_antigravity_conversation "$conversation_id")" || return 0
  fi
  [ -n "$resp" ] || return 0
  printf '%s' "$resp" | jq -r '.annotations.title // empty | select(type == "string")' 2>/dev/null | tr -d '\r\n' || return 0
}
