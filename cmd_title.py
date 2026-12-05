#!/usr/bin/env python3
"""cmd-title: name each herdr tab after the program running in its focused pane.

    claude     codex     train.py     ssh     zsh

Program name only, no arguments; python shows the script or `-m` module it runs.

Started by herdr (startup hook) as `cmd_title.py start`, which detaches a single
`run` loop. Every POLL seconds the loop reads one session snapshot, asks for the
foreground process of each tab's focused pane, and renames the tabs whose name
no longer matches.

A tab you rename by hand is left alone ("locked"). The plugin action
"Command Title: take back hand-named tabs" (`cmd_title.py unlock`) releases them.
`cmd_title.py stop` stops the loop.

Settings (environment, all optional):
    CMD_TITLE_POLL_MS   poll interval in ms, default 1000
    CMD_TITLE_MAX       longest name in terminal columns, default 32
"""

import fcntl
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import unicodedata

POLL = int(os.environ.get("CMD_TITLE_POLL_MS", "1000")) / 1000
MAX_COLS = int(os.environ.get("CMD_TITLE_MAX", "32"))
SOCKET = os.environ.get("HERDR_SOCKET_PATH") or os.path.expanduser("~/.config/herdr/herdr.sock")
PLUGIN_ID = os.environ.get("HERDR_PLUGIN_ID") or "luoleicn.cmd-title"
# herdr passes the plugin's state dir; the fallback is the same place, for
# running `cmd_title.py stop` / `unlock` by hand.
STATE_DIR = os.environ.get("HERDR_PLUGIN_STATE_DIR") or os.path.expanduser(
    "~/.local/state/herdr/plugins/luoleicn.cmd-title")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
LOCK_FILE = os.path.join(STATE_DIR, "run.lock")
UNLOCK_FLAG = os.path.join(STATE_DIR, "unlock.request")
LOG_FILE = os.path.join(STATE_DIR, "cmd-title.log")
AUTO_TITLE_NAMES = os.path.expanduser("~/.config/herdr-auto-title/manual-names.json")

INTERPRETERS = re.compile(r"^(python[0-9.]*|node|bun|deno|ruby|perl|bash|sh|zsh)$")
SCRIPT_EXT = re.compile(r"\.(py|js|mjs|cjs|ts|rb|pl|sh)$")
PYTHON = re.compile(r"^python[0-9.]*$")


def python_target(args):
    """What a python process runs: `train.py`, or the module of `-m pytest`.

    None for the REPL, `-c CODE` and `-` (stdin): the label stays "python3".
    """
    i = 0
    while i < len(args):
        a = args[i]
        if a == "-m":
            return args[i + 1] if i + 1 < len(args) else None
        if a.startswith("-m"):                     # -mpytest
            return a[2:]
        if a.startswith("-c") or a == "-":
            return None
        if a in ("-X", "-W"):                      # options that take a value
            i += 2
            continue
        if a == "--":
            return os.path.basename(args[i + 1]) if i + 1 < len(args) else None
        if a.startswith("-"):
            i += 1
            continue
        return os.path.basename(a)
    return None


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


# ------------------------------------------------------------------ herdr API
def call(method, params=None, timeout=3.0):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    try:
        s.connect(SOCKET)
        s.sendall((json.dumps({"id": "cmd-title", "method": method,
                               "params": params or {}}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    reply = json.loads(buf)
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]


# ------------------------------------------------------------------ naming
def width(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def truncate(text, cols):
    if width(text) <= cols:
        return text
    out = ""
    for c in text:
        if width(out + c) > cols - 1:
            break
        out += c
    return out.rstrip() + "…"


def command_label(info):
    """The program the pane is running, by name only, without arguments."""
    procs = info.get("foreground_processes") or []
    if not procs:
        return None
    pgid = info.get("foreground_process_group_id")
    proc = next((p for p in procs if p.get("pid") == pgid), procs[0])
    argv = proc.get("argv") or [proc.get("name") or ""]
    name = os.path.basename(argv[0]).lstrip("-") or proc.get("name") or ""
    # The one exception to "program name only": python shows what it runs,
    # `python3 train.py --cfg a.yaml` → "train.py", `python -m pytest` → "pytest".
    if PYTHON.match(name) and proc.get("pid") != info.get("shell_pid"):
        return truncate(python_target(argv[1:]) or name, MAX_COLS) or None
    # A CLI tool launched through its interpreter (`node /…/bin/codex`) is that
    # tool, not "node"; a script (`bash run.sh`) still shows the interpreter.
    if INTERPRETERS.match(name) and len(argv) > 1 and argv[1].startswith("/") \
            and not SCRIPT_EXT.search(argv[1]):
        name = os.path.basename(argv[1])
    return truncate(name, MAX_COLS) or None


# ------------------------------------------------------------------ state
def load_state():
    try:
        with open(STATE_FILE) as f:
            st = json.load(f)
        return {"owned": dict(st.get("owned", {})), "locked": set(st.get("locked", []))}, True
    except (OSError, ValueError):
        return {"owned": {}, "locked": set()}, False


def save_state(st):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"owned": st["owned"], "locked": sorted(st["locked"])}, f,
                  ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


def auto_title_owned():
    """Labels the old auto-title plugin had set: safe to take over once."""
    try:
        with open(AUTO_TITLE_NAMES) as f:
            return json.load(f).get("owned_tabs", {})
    except (OSError, ValueError):
        return {}


# ------------------------------------------------------------------ loop
def poll(st, legacy):
    snap = call("session.snapshot")["snapshot"]
    focused = {l["tab_id"]: l.get("focused_pane_id") for l in snap.get("layouts", [])}
    first_pane = {}
    for p in snap.get("panes", []):
        first_pane.setdefault(p["tab_id"], p["pane_id"])
    changed = False
    live = set()

    if os.path.exists(UNLOCK_FLAG):
        os.remove(UNLOCK_FLAG)
        if st["locked"]:
            log(f"unlock: taking back {sorted(st['locked'])}")
            st["locked"].clear()
            st["owned"] = {}
            changed = True
        legacy = {}
        unlock_all = True
    else:
        unlock_all = False

    for tab in snap.get("tabs", []):
        tid, label = tab["tab_id"], tab.get("label") or ""
        live.add(tid)
        if tid in st["locked"]:
            continue
        if tid in st["owned"]:
            if label != st["owned"][tid]:          # renamed by hand since we named it
                st["locked"].add(tid)
                del st["owned"][tid]
                changed = True
                log(f"{tid}: renamed by hand to {label!r}, leaving it alone")
                continue
        # herdr shows an unnamed tab as its position ("3"); `number` in the
        # snapshot is a creation counter, not that position, so test the shape.
        elif not (unlock_all or label.isdigit() or label == ""
                  or legacy.get(tid) == label):
            st["locked"].add(tid)                  # a name we did not give it
            changed = True
            log(f"{tid}: has its own name {label!r}, leaving it alone")
            continue

        pane = focused.get(tid) or first_pane.get(tid)
        if not pane:
            continue
        try:
            info = call("pane.process_info", {"pane_id": pane})["process_info"]
        except (RuntimeError, OSError, ValueError):
            continue
        want = command_label(info)
        if not want:
            continue
        if want != label:
            call("tab.rename", {"tab_id": tid, "label": want})
        if st["owned"].get(tid) != want:
            st["owned"][tid] = want
            changed = True

    for tid in list(st["owned"]):
        if tid not in live:
            del st["owned"][tid]
            changed = True
    for tid in list(st["locked"]):
        if tid not in live:
            st["locked"].discard(tid)
            changed = True
    if changed:
        save_state(st)


def still_enabled():
    plugins = call("plugin.list").get("plugins", [])
    return any(p.get("plugin_id") == PLUGIN_ID and p.get("enabled") for p in plugins)


def take_over_lock():
    """One loop per user: a new instance replaces the running one."""
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        try:
            old = int(os.pread(fd, 32, 0).decode().strip() or 0)
            if old and old != os.getpid():
                os.kill(old, signal.SIGTERM)
        except (ValueError, ProcessLookupError, PermissionError):
            pass
        fcntl.flock(fd, fcntl.LOCK_EX)           # wait for the old one to exit
    os.ftruncate(fd, 0)
    os.pwrite(fd, str(os.getpid()).encode(), 0)
    return fd


def run():
    os.makedirs(STATE_DIR, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    _lock = take_over_lock()
    st, had_state = load_state()
    legacy = {} if had_state else auto_title_owned()
    log(f"started pid={os.getpid()} poll={POLL}s socket={SOCKET}")
    failures = 0
    rounds = 0
    while True:
        try:
            # herdr does not stop a startup process on uninstall or disable:
            # check now and then that this plugin is still wanted.
            if rounds % 10 == 0 and not still_enabled():
                log(f"{PLUGIN_ID} is disabled or uninstalled, exiting")
                return
            rounds += 1
            poll(st, legacy)
            legacy = {}                               # only on the very first poll
            failures = 0
        except (OSError, ValueError, RuntimeError, KeyError) as e:
            failures += 1
            if failures in (1, 10):
                log(f"poll failed ({failures}): {e}")
            if failures >= 30:                        # herdr gone for ~30 s: quit
                log("herdr unreachable, exiting")
                return
        time.sleep(POLL)


def start():
    """Detach a `run` loop and return at once (startup hook / restart action)."""
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(LOG_FILE, "a") as out:
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "run"],
                         stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                         start_new_session=True, close_fds=True)
    print("cmd-title started")


def stop():
    try:
        with open(LOCK_FILE) as f:
            os.kill(int(f.read().strip()), signal.SIGTERM)
        print("cmd-title stopped")
    except (OSError, ValueError):
        print("cmd-title was not running")


def unlock():
    os.makedirs(STATE_DIR, exist_ok=True)
    open(UNLOCK_FLAG, "w").close()
    print("cmd-title: hand-named tabs will be renamed on the next poll")


# ------------------------------------------------------------------ setup
UI_HEADER = re.compile(r"^[ \t]*\[[ \t]*ui[ \t]*\][ \t]*(#.*)?$", re.M)
SETUP_LINES = ("# added by luoleicn.cmd-title: tabs are named by the plugin, so\n"
               "# do not ask for a name when a tab is created\n"
               "prompt_new_tab_name = false\n")


def herdr_config_path():
    """Where herdr reads config.toml, as herdr itself resolves it."""
    if os.environ.get("HERDR_CONFIG_PATH"):
        return os.environ["HERDR_CONFIG_PATH"]
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "herdr", "config.toml")


def toml_parse(text):
    try:
        import tomllib                         # Python 3.11+
    except ImportError:
        return None                            # cannot check; caller falls back
    return tomllib.loads(text)


def setup():
    """Install step: set `[ui] prompt_new_tab_name = false` once.

    Runs as the plugin's [[build]] command, so `herdr plugin install` shows it
    before you confirm. It only adds the setting when config.toml does not set
    it at all: a value you chose yourself, true or false, is left alone, which
    also keeps reinstalls and updates from changing anything. Never fails the
    install: any problem is reported and the file is left as it was.
    """
    path = herdr_config_path()
    try:
        text = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
        try:
            parsed = toml_parse(text)
        except ValueError as e:                # TOMLDecodeError
            print(f"cmd-title setup: {path} does not parse ({e}); left unchanged")
            return
        if parsed is not None:
            already = "prompt_new_tab_name" in parsed.get("ui", {})
        else:
            already = re.search(r"^[ \t]*(ui\.)?prompt_new_tab_name[ \t]*=", text, re.M)
        if already:
            print(f"cmd-title setup: {path} already sets prompt_new_tab_name; left unchanged")
            return

        m = UI_HEADER.search(text)
        if m:
            end = m.end() + 1 if m.end() < len(text) else m.end()
            new = text[:end] + ("" if text[:end].endswith("\n") else "\n") \
                + SETUP_LINES + text[end:]
        else:
            new = text + ("\n" if text and not text.endswith("\n") else "") \
                + ("\n" if text else "") + "[ui]\n" + SETUP_LINES
        try:
            check = toml_parse(new)
        except ValueError as e:
            print(f"cmd-title setup: could not add the setting safely ({e}); "
                  f"add `prompt_new_tab_name = false` under [ui] in {path} yourself")
            return
        if check is not None and check.get("ui", {}).get("prompt_new_tab_name") is not False:
            print(f"cmd-title setup: unexpected result; {path} left unchanged")
            return

        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        tmp = path + ".cmd-title.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(new)
        if os.path.exists(path):
            os.chmod(tmp, os.stat(path).st_mode & 0o7777)
        os.replace(tmp, path)
        print(f"cmd-title setup: set [ui] prompt_new_tab_name = false in {path}")
    except OSError as e:
        print(f"cmd-title setup: could not update {path} ({e}); "
              f"add `prompt_new_tab_name = false` under [ui] yourself")
        return

    try:                                       # tell running herdr clients
        r = subprocess.run(["herdr", "server", "reload-config"], capture_output=True,
                           text=True, timeout=10)
        print("cmd-title setup: herdr config reloaded" if r.returncode == 0 else
              "cmd-title setup: herdr not running; the setting applies on next start")
    except (OSError, subprocess.TimeoutExpired):
        print("cmd-title setup: could not reach herdr; the setting applies on next start")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"
    {"start": start, "restart": start, "run": run, "stop": stop, "unlock": unlock,
     "setup": setup}.get(
        cmd, lambda: sys.exit(f"usage: {sys.argv[0]} start|restart|run|stop|unlock|setup"))()
