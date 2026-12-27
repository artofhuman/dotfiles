#!/bin/sh
# wait.sh PANE: block until this agent is done, blocked, error, exited or closed; print one line.
# One waiter per lane: a tmux channel keeps one early signal, but only for one waiter.
: "${TMUX:?}"
w=$(tmux display -p -t "$1" '#{window_id}' 2>/dev/null)
while :; do
  s=$(tmux display -p -t "$1" '#{pane_id} #{?pane_dead,exited,#{@agent_state}} #{@agent_kind} #{@agent_msg}' 2>/dev/null)
  case $s in
    "$1 done"*|"$1 blocked"*|"$1 error"*|"$1 exited"*) echo "$s"; exit 0 ;;
    "$1 "*) ;;
    *) echo "$1 closed"; exit 0 ;;
  esac
  tmux wait-for "agent-$w" || { echo "$1 closed (server gone)"; exit 0; }
done
