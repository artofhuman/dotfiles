#!/bin/sh
# lane.sh "NAME" DIR CMD...: start an agent in a new window of this session, without focus; print "WINDOW PANE"
: "${TMUX:?}" "${TMUX_PANE:?}"   # never fall back to the default server
d=$(cd "$(dirname "$0")" && pwd); n=$1; c=$2; shift 2
# the pane sets its own options before the agent starts, so a fast exit is not lost
r=$(tmux new-window -d -P -F '#{window_id} #{pane_id}' -t "$(tmux display -p -t "$TMUX_PANE" '#{session_id}'):" -n "$n" -c "$c" -- sh -c '
  tmux set -p -t "$TMUX_PANE" remain-on-exit on \; set -p -t "$TMUX_PANE" remain-on-exit-format "$0"
  exec "$@"' ' Lane exited, status #{pane_dead_status}. To close this tab: Ctrl+A, then Enter ' \
  "$d/agent-run.py" "$@") || exit 1
tmux set -w -t "${r%% *}" automatic-rename off \; set -w -t "${r%% *}" allow-rename off
echo "$r"
