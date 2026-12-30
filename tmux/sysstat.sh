#!/bin/sh
# sysstat.sh: print "MEM CPU HDD" every 5 s for status-right; tmux shows the last line
total=$(sysctl -n hw.memsize)
iostat -n 0 -w 5 | while read -r us sy id _; do
  case $id in ''|*[!0-9]*) continue ;; esac
  # the first sample is the average since boot
  [ -z "$seen" ] && seen=1 && continue
  # as in Activity Monitor: app + wired + compressed
  mem=$(vm_stat | awk -v total="$total" '
    /page size of/ { size = $8 }
    /^Anonymous pages|^Pages wired|^Pages occupied/ { n += $NF }
    /^Pages purgeable/ { n -= $NF }
    END { printf "%d", n * size * 100 / total }')
  hdd=$(df -k /System/Volumes/Data | awk 'NR == 2 { print $5 + 0 }')
  printf 'MEM %2d%%  CPU %2d%%  HDD %2d%%\n' "$mem" $((100 - id)) "$hdd" || exit
done
