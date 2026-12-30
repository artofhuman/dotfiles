#!/Library/Developer/CommandLineTools/usr/bin/python3 -I
"""agent-run.py CMD...: run an agent in a pty and turn its OSC 7501 status into tmux pane options.

tmux does not know OSC 7501 and answers DA1 itself, so claude decides "not supported".
This wrapper sits before tmux, so its reply comes first. All other bytes pass unchanged.
The status also goes through tmux to the outer terminal (kitty tab), one record per pane.
"""
import base64, fcntl, os, pty, queue, re, select, signal, subprocess, sys, termios, threading, time, tty

PANE, LOG = os.environ["TMUX_PANE"], os.environ.get("AGENT_LOG")
os.environ["TMUX"]  # fail early: without it tmux would talk to the default server
SETSTATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "setstate.sh")
START = b"\x1b]7501;"
REPORT = re.compile(rb"\x1b\]7501;([^\x07\x1b]*)(?:\x07|\x1b\\)")
REPLY = b"\x1b]7501;?:states=idle,working,done,blocked,error:kinds=permission,question,auth\x1b\\"
STATES = {"idle", "working", "done", "blocked", "error", "clear"}
RECORD = "tmux-" + PANE[1:]
jobs, last = queue.Queue(), None


def run_quiet(*cmd):
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass  # a missing script must not write into the agent's screen


def worker():
    run_quiet("tmux", "set", "-p", "-t", PANE, "@agent_cmd", os.path.basename(sys.argv[1]))  # tab name
    while (new := jobs.get()) is not None:
        run_quiet(SETSTATE, PANE, *new)
    run_quiet("tmux", "set", "-pu", "-t", PANE, "@agent_cmd", ";", "set", "-pu", "-t", PANE, "allow-passthrough")


def text(v):
    try:
        s = base64.b64decode(v + "=" * (-len(v) % 4)).decode()
    except ValueError:
        return ""
    return "".join(c for c in s if c.isprintable())[:200]


def outer(state, kind, msg):
    """The report for the outer terminal."""
    kind = f":kind={kind}" if kind else ""
    msg = ":msg=" + base64.b64encode(msg.encode()).decode() if msg else ""
    return f"\x1b]7501;state={state}:id={RECORD}{kind}{msg}\x07".encode()


def through(seq):
    return b"\x1bPtmux;" + seq.replace(b"\x1b", b"\x1b\x1b") + b"\x1b\\"


def leave():
    """Remove the record. In a killed pane only the tty of the client is left."""
    seq = outer("clear", "", "")
    try:
        return write_all(1, through(seq))
    except OSError:
        pass
    try:
        ttys = subprocess.run(["tmux", "list-clients", "-t", SESSION, "-F", "#{client_tty}"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout.split()
        for path in ttys:
            out = os.open(path, os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK)
            os.write(out, seq)
            os.close(out)
    except OSError:
        pass


def report(m):
    """Take one report out of the output, return what goes to tmux in its place."""
    global typed
    body = m[1]
    if body == b"?":
        typed += REPLY
        return b""
    kv = dict(p.split("=", 1) for p in body.decode("ascii", "ignore").split(":") if "=" in p)
    if kv.get("state") not in STATES or "id" in kv:  # child records are ignored
        return b""
    new = kv["state"], kv.get("kind", "") if kv["state"] == "blocked" else "", text(kv.get("msg", ""))
    return through(outer(*new)) if status(*new) else b""


def status(*new):
    global last
    if new == last:
        return False
    last = new
    jobs.put(new)
    if LOG:
        with open(LOG, "a") as f:
            print(f"{time.time():.3f}", PANE, "osc", *new, file=f)
    return True


def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def exit_code(st):
    return 128 + os.WTERMSIG(st) if os.WIFSIGNALED(st) else os.WEXITSTATUS(st)


def lead():
    """Leader of the pty session. The agent is its job, so Ctrl+Z can stop the agent."""
    signal.signal(signal.SIGTTOU, signal.SIG_IGN)
    job = os.fork()
    if job == 0:
        os.setpgid(0, 0)
        os.tcsetpgrp(0, os.getpid())
        signal.signal(signal.SIGTTOU, signal.SIG_DFL)
        os.environ["PI_PROGRAM_STATUS"] = "1"
        try:
            os.execvp(sys.argv[1], sys.argv[1:])
        except OSError as e:
            os.write(2, f"{sys.argv[1]}: {e.strerror}\n".encode())
            os._exit(127)

    def forward(n, _):
        try:
            os.killpg(job, n)
        except OSError:
            pass

    for s in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, forward)
    while True:
        st = os.waitpid(job, os.WUNTRACED)[1]
        if not os.WIFSTOPPED(st):
            os._exit(exit_code(st))
        os.kill(os.getpid(), signal.SIGSTOP)  # the wrapper sees this and stops too
        os.tcsetpgrp(0, job)
        forward(signal.SIGCONT, None)


SESSION = subprocess.run(["tmux", "set", "-p", "-t", PANE, "allow-passthrough", "all", ";", "display", "-p", "-t", PANE, "#{session_id}"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True).stdout.strip()
pid, fd = pty.fork()
if pid == 0:
    lead()


def resize(*_):
    fcntl.ioctl(fd, termios.TIOCSWINSZ, fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))


def hangup(n, _):
    try:
        os.killpg(pid, n)
    except OSError:
        pass


def suspend():
    termios.tcsetattr(0, termios.TCSADRAIN, old)
    os.kill(0, signal.SIGTSTP)  # ignored by the kernel in a lane: no shell to return to
    time.sleep(0.05)
    tty.setraw(0)
    resize()
    os.kill(pid, signal.SIGCONT)


wake, wake_w = os.pipe()
for f in (wake, wake_w, fd):
    os.set_blocking(f, False)
signal.set_wakeup_fd(wake_w, warn_on_full_buffer=False)
signal.signal(signal.SIGCHLD, lambda *_: None)
signal.signal(signal.SIGWINCH, resize)
for s in (signal.SIGTERM, signal.SIGHUP):
    signal.signal(s, hangup)
resize()
t = threading.Thread(target=worker)
t.start()
old = termios.tcgetattr(0)
tty.setraw(0)
held, typed, code = b"", b"", None
try:
    while True:
        # a held partial sequence is released if the rest does not come
        ready, room, _ = select.select([0, fd, wake], [fd] if typed else [], [], 0.05 if held else None)
        if 0 in ready:
            data = os.read(0, 65536)
            if not data:
                break
            typed += data
        if room:
            try:
                typed = typed[os.write(fd, typed):]
            except BlockingIOError:
                pass
            except OSError:
                break
        if fd in ready:
            try:
                data = os.read(fd, 65536)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            data, held = held + data, b""
            data = REPORT.sub(report, data)
            i = data.rfind(b"\x1b")
            if i >= 0 and len(data) - i <= 4096 and (START.startswith(data[i:]) or data[i:].startswith(START)):
                data, held = data[:i], data[i:]
            write_all(1, data)
        elif wake in ready:  # only when the output is drained
            os.read(wake, 4096)
            got, st = os.waitpid(pid, os.WNOHANG | os.WUNTRACED)
            if got and os.WIFSTOPPED(st):
                suspend()
            elif got:
                code = exit_code(st)
                break
        elif held and not ready:
            write_all(1, held)
            held = b""
finally:
    os.close(fd)  # hang up whatever is left
    leave()
    status("clear", "", "")
    jobs.put(None)
    t.join()
    try:
        termios.tcsetattr(0, termios.TCSADRAIN, old)
    except termios.error:
        pass  # the tmux pane is already gone
sys.exit(exit_code(os.waitpid(pid, 0)[1]) if code is None else code)
