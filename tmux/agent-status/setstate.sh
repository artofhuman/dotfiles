#!/bin/sh
# setstate.sh PANE STATE KIND MSG: the only place that writes status; wakes the waiter of this window
: "${TMUX:?}"   # never fall back to the default server
s=$2; [ "$s" = clear ] && s=
m=$(printf %s "$4" | sed 's/;$/\\;/')   # a trailing ; would end the tmux command
exec tmux set -p -t "$1" @agent_state "$s" \; set -p -t "$1" @agent_kind "$3" \; set -p -t "$1" @agent_msg "$m" \; \
  run-shell -C -t "$1" 'wait-for -S "agent-#{window_id}"'
