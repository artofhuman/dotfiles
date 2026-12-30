#!/Library/Developer/CommandLineTools/usr/bin/python3 -I
"""test.py: agent status in the tmux tabs, on the servers st-dev and st-view. No real agents.

st-view shows a client of st-dev, so a capture of it is the real screen with the status line.
TMUX_CONF=FILE and ZSH_BLOCK=FILE test other files than the ones in the dotfiles.
"""
import base64, fcntl, os, pty, re, select, shutil, signal, struct, subprocess, sys, tempfile, termios, time

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.environ.get("TMUX_CONF") or HERE + "/../tmux.conf.symlink"
TMP = os.path.realpath(tempfile.mkdtemp(prefix="agent-status-"))
ENV = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "SHELL", "TMPDIR") if k in os.environ}
ENV.update(PATH=TMP + ":" + os.environ["PATH"], TERM="xterm-256color", LANG="en_US.UTF-8", ZDOTDIR=TMP)
FRAMES = "◐◓◑◒"
fails = []


def put(name, text):
    with open(f"{TMP}/{name}", "w") as f:
        f.write(text)
    os.chmod(f"{TMP}/{name}", 0o755)


rc = open(os.environ.get("ZSH_BLOCK") or HERE + "/../../zsh/zshrc.symlink").read()
block = re.search(r"^# ---- Agents.*?^# ---- End Agents$", rc, re.S | re.M)[0]
put(".zshrc", f"path=({TMP} $path)\nPS1='%% '\nunset HISTFILE\n{block}\nalias cc-work='CLAUDE_CONFIG_DIR=$HOME/.claude-work claude'\n")
put("pbcopy", "#!/bin/sh\ncat >/dev/null\n")
put("claude", r'''#!/bin/bash
# fake agent: asks for OSC 7501 support, reports "idle", then one key is one state
wrapped=0 p=$$
while [ "$p" -gt 1 ]; do
  case $(ps -o command= -p "$p") in *agent-run.py*) wrapped=1;; esac
  p=$(ps -o ppid= -p "$p" | tr -d ' ')
done
if [ "$1" = -p ] || ! [ -t 1 ]; then echo "plain wrapped=$wrapped args=$*"; exit 0; fi
r() { printf '\e]7501;state=%s:app=fake:msg=%s\e\\' "$1" "$(printf %s "$2" | base64)"; }
old=$(stty -g); stty -echo -icanon
printf '\e]7501;?\e\\'
if IFS= read -r -t 1 -d '\' a; then echo "supported dir=$CLAUDE_CONFIG_DIR args=$*"; else echo "unknown dir=$CLAUDE_CONFIG_DIR"; fi
r idle
trap 'stty -echo -icanon; echo "back again"' CONT
while IFS= read -r -n 1 k; do
  case $k in
    i) r idle;; w) r working;; d) r done;; e) r error "It broke";;
    b) r blocked:kind=question 'Which #[fg=red]branch, a or b?';;
    p) r blocked:kind=permission 'approve Bash: ls';;
    z) stty "$old"; kill -TSTP 0;;
    q) stty "$old"; exit 3;;
  esac
done
''')
os.symlink("claude", TMP + "/pi")


def run(sock, *a):
    r = subprocess.run(["tmux", "-L", sock, *a], capture_output=True, text=True, env=ENV)
    return (r.stdout + r.stderr).rstrip("\n")


def tm(*a):
    return run("st-dev", *a)


def view(*a):
    return run("st-view", *a)


def check(name, ok, seen=None):
    if not ok:
        fails.append(name)
    print("PASS" if ok else "FAIL", name, "" if seen is None else f"-> {seen}", flush=True)


def keys(*ks, wait=1.0):
    """Type into the client: a name like C-a is a key, =text is typed as is."""
    for k in ks:
        view("send-keys", "-l", k[1:]) if k.startswith("=") else view("send-keys", k)
        time.sleep(0.15)
    time.sleep(wait)


def shown(color=False):
    return view("capture-pane", "-p", *(["-e"] if color else []))


def bar():
    return shown().split("\n")[0].rstrip()


def tabs():
    return re.sub(r"\s+MEM .*", "", bar())


def state(pane, *new):
    subprocess.run([HERE + "/setstate.sh", pane, *new], env=dict(ENV, TMUX=tm("display", "-p", "#{socket_path}") + ",0,0"))


def server(conf, *cmd):
    """Start both servers, return what tmux says about the config."""
    out = tm("-f", conf, "new-session", "-d", "-s", "one", "-x", "120", "-y", "30", "-c", TMP, *cmd)
    view("-f", "/dev/null", "new-session", "-d", "-x", "120", "-y", "30", "env -u TMUX tmux -L st-dev attach -t one")
    view("set", "-g", "status", "off")
    view("set", "-g", "escape-time", "0")
    time.sleep(1.5)
    return out


def stop():
    view("kill-server")
    tm("kill-server")
    time.sleep(0.3)


def sh(script, pane):
    env = dict(ENV, TMUX=tm("display", "-p", "#{socket_path}") + ",0,0", TMUX_PANE=pane)
    return subprocess.Popen(["sh", "-c", script], cwd=HERE, env=env, stdout=subprocess.PIPE, text=True)


def zsh(cmd, extra):
    """Run cmd in an interactive zsh in a pty of its own."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execve("/bin/zsh", ["zsh", "-ic", cmd], dict(ENV, **extra))
    out, end = b"", time.time() + 5
    while time.time() < end and b"dir=" not in out:
        try:
            out += os.read(fd, 4096)
        except OSError:
            break
    os.write(fd, b"q")
    time.sleep(0.3)
    os.close(fd)
    os.waitpid(pid, 0)
    return "unknown" if b"unknown" in out else "supported" if b"supported" in out else repr(out)


def config():
    print("== config")
    out = server(CONF)
    check("starts with no errors", out == "" and "tmux.conf" not in shown(), out)
    out = tm("source-file", CONF)
    check("loads a second time with no errors", out == "", out)
    keys("C-a", "=к", wait=0.3)
    check("reload with the Cyrillic key", "Reloaded!" in bar(), bar())
    hidden = open(CONF).read().replace("agent-status", "no-such-folder")
    put("other.conf", hidden)
    out = tm("source-file", TMP + "/other.conf")
    check("the config does not need the scripts folder", out == "" and "run-shell \"" not in hidden, out)


def tab_marks():
    print("== marks in the tabs")
    keys("=claude", "Enter", wait=3)
    check("claude runs in the wrapper", "supported dir=" in shown())
    check("tab name is the agent, idle mark", tabs() == "one  1 claude ·", tabs())
    keys("C-a", "=c", wait=1.5)
    keys("C-a", "=1", wait=0.5)
    widths, seen = set(), {}
    for k, name in zip("bpdew", ("question", "permission", "done", "error", "working")):
        keys("=" + k, wait=1.2)
        line = tabs()
        seen[name] = line
        widths.add(len(line))
        print(f"     {name:<11}{line}")
    want = {"question": "?", "permission": "!", "done": "✓", "error": "✗"}
    check("mark of each state", all(f"claude {m}  2 zsh" in seen[n] for n, m in want.items()), "")
    frames = []
    for _ in range(12):
        m = re.search(f"claude ([{FRAMES}])  2 zsh$", tabs())
        if m and (not frames or frames[-1] != m[1]):
            frames.append(m[1])
        widths.add(len(tabs()))
        time.sleep(0.4)
    check("working moves", len(set(frames)) >= 3, frames)
    check("the width never changes", len(widths) == 1, widths)
    keys("C-a", "=2", wait=0.6)
    check("working also in a tab in the background", re.search(f"claude [{FRAMES}]  2 zsh$", tabs()), tabs())
    print("     colors:", shown(True).split("\n")[0].split("  ")[0:4])
    keys("C-a", "=1", wait=0.4)


def urgent():
    print("== several agents in one tab")
    pane = tm("split-window", "-d", "-t", "one:1", "-P", "-F", "#{pane_id}")
    first = tm("list-panes", "-t", "one:1", "-F", "#{pane_id}").split("\n")[0]
    order = ["blocked", "error", "exited", "working", "done", "idle"]
    marks = {"blocked": "?", "error": "✗", "exited": "○", "working": FRAMES, "done": "✓", "idle": "·"}
    got = []
    for hi, lo in zip(order, order[1:]):
        for a, b in ((hi, lo), (lo, hi)):
            state(first, a, "question" if a == "blocked" else "", "")
            state(pane, b, "question" if b == "blocked" else "", "")
            time.sleep(1.1)
            m = re.search(r"claude (.)  2", tabs())
            got.append(bool(m) and m[1] in marks[hi])
    check("the most urgent one wins, in both orders", all(got) and len(got) == 10, got)
    tm("kill-pane", "-t", pane)
    state(first, "blocked", "question", "Which #[fg=red]branch, a or b?")


def tree():
    print("== choose-tree")
    for k in "wц":
        keys("C-a", "=" + k, wait=0.8)
        line = [x for x in shown().split("\n") if "claude" in x and "branch" in x][:1]
        check(f"Ctrl+A {k} shows the mark and the question", bool(line) and "? claude" in line[0] and "Which #[fg=red]branch, a or b?" in line[0], line)
        keys("=q", wait=0.3)


def sessions():
    print("== two sessions")
    tm("new-session", "-d", "-s", "two", "-x", "120", "-y", "30", "-c", TMP)
    keys("=b", wait=1.2)
    check("own session is not in status-right", "one" not in bar()[20:], bar())
    tm("switch-client", "-t", "two")
    time.sleep(1.2)
    check("blocked agent of another session", re.search(r"\? one  MEM ", bar()), bar())
    pane = tm("list-panes", "-t", "one:1", "-F", "#{pane_id}")
    tm("send-keys", "-t", pane, "p")
    time.sleep(1.2)
    check("permission there", re.search(r"! one  MEM ", bar()), bar())
    tm("send-keys", "-t", pane, "w")
    time.sleep(1.2)
    check("gone after the answer", "one" not in bar(), bar())
    tm("switch-client", "-t", "one")
    time.sleep(0.5)


def shell():
    print("== shell")
    keys("=z", wait=1)
    keys("=echo shell-$((40+2))", "Enter", wait=0.4)
    check("Ctrl+Z gives the shell back", "suspended" in shown() and "shell-42" in shown())
    keys("=fg", "Enter", wait=0.8)
    check("fg continues", "back again" in shown())
    keys("=q", wait=1)
    keys("=clear; claude", "Enter", wait=2.5)
    keys("=q", wait=0.5)
    keys("=echo code=$?", "Enter", wait=2)
    check("after exit the tab is normal, exit code is kept", "code=3" in shown() and tabs() == "one  1 zsh  2 zsh", tabs())
    keys("=clear; cc-work x", "Enter", wait=2.5)
    check("cc-work passes CLAUDE_CONFIG_DIR", f"supported dir={ENV['HOME']}/.claude-work args=x" in shown())
    keys("=q", wait=0.5)
    keys("=clear; claude -p x; claude y | cat; pi", "Enter", wait=3.5)
    check("claude -p and a pipe run plain", "wrapped=0 args=-p x" in shown() and "wrapped=0 args=y" in shown())
    check("pi runs in the wrapper", "supported dir=" in shown() and "1 pi ·" in tabs(), tabs())
    keys("=q", wait=0.5)
    os.mkdir(TMP + "/bad")
    open(TMP + "/bad/.python-version", "w").write("9.9.9\n")
    put("python3", "#!/bin/sh\nexit 1\n")
    keys("=clear; cd bad; claude", "Enter", wait=2.5)
    check("a broken python3 and .python-version do not matter", "supported dir=" in shown())
    keys("=q", wait=0.5)
    got = zsh("claude", {})
    check("no TMUX: plain claude", got == "unknown", got)
    got = zsh("claude", {"TMUX": tm("display", "-p", "#{socket_path}") + ",1,0", "TMUX_PANE": "%0"})
    check("with TMUX: wrapper", got == "supported", got)
    keys("C-a", "=с", wait=1)
    keys("=exit", "Enter", wait=1)
    check("exit closes a normal tab", tabs() == "one  1 zsh  2 zsh", tabs())


def outer():
    """What the outer terminal gets, on raw clients of both sessions."""
    print("== status for the outer terminal")
    fds = []
    for s in ("one", "two"):
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe("tmux", ["tmux", "-L", "st-dev", "attach", "-t", s], ENV)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("4H", 30, 120, 0, 0))
        fds.append((pid, fd))

    def got():
        res = []
        for _, fd in fds:
            out = b""
            while select.select([fd], [], [], 0.3)[0] and len(out) < 1 << 20:
                out += os.read(fd, 65536)
            res.append([x.decode() for x in re.findall(rb"\x1b\]7501;([^\x07\x1b]*)\x07", out)])
        return res

    got()
    win, pane = tm("new-window", "-d", "-t", "one:", "-P", "-F", "#{window_id} #{pane_id}", "zsh").split()
    rec = "id=tmux-" + pane[1:]
    time.sleep(1)
    tm("send-keys", "-t", pane, "claude", "Enter")
    time.sleep(2)
    seen = got()
    check("idle from a tab in the background", seen == [[f"state=idle:{rec}"], []], seen)
    tm("send-keys", "-t", pane, "wwp")
    time.sleep(1)
    seen = got()
    msg = base64.b64encode(b"approve Bash: ls").decode()
    check("each change once, with kind and message", seen == [[f"state=working:{rec}", f"state=blocked:{rec}:kind=permission:msg={msg}"], []], seen)
    tm("send-keys", "-t", pane, "q")
    time.sleep(1)
    seen = got()
    check("exit clears it", seen == [[f"state=clear:{rec}"], []], seen)
    check("passthrough is off again", tm("show", "-p", "-t", pane, "allow-passthrough") == "")
    tm("send-keys", "-t", pane, "claude", "Enter")
    time.sleep(2)
    tm("send-keys", "-t", pane, "w")
    time.sleep(0.5)
    got()
    tm("kill-window", "-t", win)
    time.sleep(1)
    seen = got()
    check("a killed tab clears it", seen == [[f"state=clear:{rec}"], []], seen)
    for pid, fd in fds:
        os.kill(pid, signal.SIGTERM)
        os.close(fd)
        os.waitpid(pid, 0)


def lanes():
    print("== lanes and wait.sh")
    here = tm("list-panes", "-t", "two:", "-F", "#{pane_id}")
    active = tm("display", "-p", "-t", "two:", "#{window_id}")
    start = lambda name, cmd: sh(f"./lane.sh '{name}' \"$HOME\" {cmd}", here).communicate()[0].split()
    ids = [start(f"lane {n}", TMP + "/claude") for n in (1, 2, 4)]
    ids.insert(2, start("lane 3", "sh -c 'sleep 6; exit 3'"))
    names = tm("list-windows", "-t", "two:", "-F", "#{window_name}").split("\n")
    check("lanes open in the session of the caller, without focus", names[1:] == ["lane 1", "lane 2", "lane 4", "lane 3"]
          and active == tm("display", "-p", "-t", "two:", "#{window_id}") and tabs() == "one  1 zsh  2 zsh", names)
    time.sleep(2)
    waits = [sh(f"./wait.sh {p}", here) for _, p in ids]
    time.sleep(1)
    check("four waiters wait", all(w.poll() is None for w in waits))
    tm("send-keys", "-t", ids[0][1], "d")
    tm("send-keys", "-t", ids[1][1], "b")
    tm("kill-window", "-t", ids[3][0])
    got = [w.communicate(timeout=15)[0].strip() for w in waits]
    want = ["done", "blocked question Which", "exited  exit 3", "closed"]
    check("done, blocked, exited, closed", all(w in g for w, g in zip(want, got)), got)
    tm("switch-client", "-t", "two")
    keys("C-a", "=4", wait=1.2)
    check("the lane stays with a hint and a mark", "Ctrl+A, then Enter" in shown() and "lane 3 ○" in tabs(), tabs())
    keys("C-a", "Enter", wait=1)
    check("Ctrl+A Enter closes it", "lane 3" not in tabs(), tabs())
    keys("C-a", "=2", wait=0.5)
    keys("C-a", "Enter", wait=0.5)
    check("but not a running one", "still running" in bar() and "lane 1" in tm("list-windows", "-t", "two:"), bar())


def same():
    """Without agents the screen must be the same as with OLD_CONF without its tab underline."""
    print("== no agents: same screen as before")
    got = []
    for conf in (os.environ["OLD_CONF"], CONF):
        server(conf)
        if conf != CONF:
            tm("set", "-gw", "window-status-current-style", "none,fg=default,bg=default")
        keys("C-a", "=c", wait=1.5)
        got.append(re.sub(r" *MEM .*?HDD +\d+%", "", shown(True)))
        stop()
    check("status line with colors", got[0] == got[1], got[1].split("\n")[0])


try:
    stop()
    config()
    tab_marks()
    urgent()
    tree()
    sessions()
    shell()
    lanes()
    outer()
    stop()
    if os.environ.get("OLD_CONF"):
        same()
finally:
    stop()
    shutil.rmtree(TMP, ignore_errors=True)
print("\n  ".join(["FAILED", *fails]) if fails else "ALL PASS")
sys.exit(bool(fails))
