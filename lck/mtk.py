"""bkerler/mtkclient, downloaded at run time (GPL-3.0, never bundled) at
kortregt's known-good commit, and run through uv (lck/uvrun.py) with only the
packages its command line needs.

The clock's BROM shows up for only 3 to 5 seconds before it hands over to the
preloader, so mtkclient has to be waiting already: the tool starts it first,
then asks for the buttons. One mtkclient session per BROM power-cycle: a
second one finds a stale BROM ("Wrong magic"). Several commands share one
session through mtkclient's `multi`.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from lck import doc, windrivers
from lck.runner import stop
from lck.downloads import fetch
from lck.modes import (helper_env, BROM_PROMPT, HINT_AFTER, NOTHING_HINT, PRELOADER_HINT, STARTED_AFTER, Mode,
                       UsbNoPermission, current)
from lck.uvrun import uv_path, uv_python

PACKAGES = ["pyusb", "pycryptodome", "pycryptodomex", "colorama", "pyserial", "keystone-engine",
            "capstone", "unicorn"]
TRIES = 5
REPROMPT_AFTER = 180
# Commands that write to the clock. Anything else mtkclient can do (writing the whole
# disk, the preloader, erasing, unlocking seccfg) is refused here.
READS = {"rf", "ro", "r", "printgpt"}
NEVER_WRITE = {"preloader", "proinfo", "nvram", "seccfg", "lk_a", "lk_b", "tee_a", "tee_b",
               "oem_bootloader_a", "oem_bootloader_b", "kb", "dkb"}
_PROGRESS = re.compile(r"(\d+(?:\.\d+)?)% (?:Read|Write)")

# mtkclient (fetched, not ours to edit) swallows the reason it can't open the clock's USB device: its
# handshake loop logs it at debug level only (issue 1: Windows, no UsbDk, nothing said). This runs it
# unchanged, and prints, each once, with "[lck]" in front: why opening USB failed, whether libusb uses
# UsbDk (Windows), and when the handshake with BROM worked.
MARK = "[lck] "
CONNECTED = MARK + "connected to the clock in BROM mode"
OPEN_FAILED = MARK + "USB open failed: "
MTK_SHIM = """import os, runpy, sys
script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path.insert(0, os.path.dirname(os.path.abspath(script)))
def say(text):
    print("[lck] " + text, flush=True)
say("mtkclient on " + sys.platform + ", Python " + sys.version.split()[0])
try:
    from mtkclient.Library.Connection import usblib
    from mtkclient.Library import Port as port
except Exception as e:
    say("can't watch mtkclient's USB connection: %r" % (e,))
else:
    seen = set()
    _connect = usblib.UsbClass.connect
    def connect(self, *a, **k):
        try:
            return _connect(self, *a, **k)
        except Exception as e:
            msg = type(e).__name__ + ": " + str(e)
            if msg not in seen:
                seen.add(msg)
                say("USB open failed: " + msg)
            raise
    usblib.UsbClass.connect = connect
    _init = usblib.UsbClass.__init__
    def init(self, *a, **k):
        _init(self, *a, **k)
        if sys.platform.startswith("win") and "backend" not in seen:
            seen.add("backend")
            if self.backend is None:
                say("libusb: not loaded")
            else:
                try:
                    code = self.backend.lib.libusb_set_option(self.backend.ctx, 1)
                except Exception as e:
                    code = repr(e)
                say("libusb UsbDk backend: %s (libusb_set_option returned %s)" % ("on" if code == 0 else "OFF", code))
    usblib.UsbClass.__init__ = init
    _handshake = port.Port.handshake
    def handshake(self, *a, **k):
        ok = _handshake(self, *a, **k)
        if ok:
            say("connected to the clock in BROM mode")
        return ok
    port.Port.handshake = handshake
runpy.run_path(script, run_name="__main__")
"""
NO_CONNECT_AFTER = 10      # seconds after BROM showed with no handshake: something stops mtkclient
NOT_SUPPORTED = ("NotImplementedError", "Operation not supported", "LIBUSB_ERROR_NOT_SUPPORTED")


def connected(text: str) -> bool:
    """mtkclient's handshake with BROM worked (the shim's line, or mtkclient's own next lines)."""
    return CONNECTED in text or "Detected regular mode" in text or "Detected iot mode" in text


def open_failures(text: str) -> list[str]:
    return [l[len(OPEN_FAILED):].strip() for l in text.splitlines() if l.startswith(OPEN_FAILED)]


def no_driver(text: str) -> bool:
    """libusb can list the device but not open it: on Windows, no UsbDk (or WinUSB) for it."""
    return any(s in f for f in open_failures(text) for s in NOT_SUPPORTED)


class MtkFailed(Exception):
    pass


class ForbiddenCommand(Exception):
    pass


class ReconnectStalled(Exception):
    """mtkclient switched the clock to high-speed USB, and it never came back: retrying can't help."""


# After the eMMC info, mtkclient switches the clock to high-speed USB, and the clock comes back as 0e8d:2001.
# Issue 5 (Windows): Windows had no driver for that ID (problem code 28), and the backup sat at 0% for over 7
# minutes. Issue 4 (Linux): the kernel couldn't enumerate it on a root port (error -71). Either way mtkclient
# waits forever, so after this long the tool stops and says what to do.
RECONNECTING = "Reconnecting to stage2 with higher speed"
RECONNECTED = "Connected to stage2 with higher speed"
RECONNECT_STALL = 90
RECONNECT_WINDOWS = (
    "The clock switched to high-speed USB for the backup and didn't come back: Windows has no driver for it in "
    "that mode (USB ID 0E8D 2001). Leave the clock plugged in as it is, and give it one now, while it's there:\n"
    "  1. Download Zadig from https://zadig.akeo.ie and run it.\n"
    "  2. Options > List All Devices, then pick the device with USB ID 0E8D 2001.\n"
    "  3. Choose WinUSB and click Install Driver (or Replace Driver).\n"
    "Then unplug the clock's round power plug, and run the same command again. Nothing was written to the "
    "clock. See " + doc("docs/drivers.md", "Windows") + ".")
RECONNECT_OTHER = (
    "The clock switched to high-speed USB for the backup and didn't come back: this computer's USB port "
    "couldn't take it in that mode. Unplug the clock's round power plug, plug its USB cable into a USB 2.0 hub "
    "(or a USB 2.0 port) instead of straight into the computer, and run the same command again. Nothing was "
    "written to the clock. See " + doc("docs/drivers.md", "If the backup stops at 0%") + ".")


def reconnect_pending(text: str) -> bool:
    """mtkclient's last word on the high-speed switch is that it's reconnecting, with no reply yet."""
    at = text.rfind(RECONNECTING)
    return at >= 0 and RECONNECTED not in text[at:]


# Issue 16 (Windows 10, UsbDk on): mtkclient itself crashed at the high-speed switch, 7 seconds in, every try. It
# exited with 0xC0000005 (an access violation) right after "Reconnecting to stage2 with higher speed". The switch
# resets the clock's USB, and mtkclient then closes the handle to the device that just left: the likely culprit is
# libusb's own code (other programs see this crash in libusb_close once their device has gone; not proven here).
# Another try crashes the same way, but mtkclient's --noreconnect skips the switch: the DA stays at full-speed USB,
# slower, but with no reset and no close.
ACCESS_VIOLATION = (0xC0000005, 0xC0000005 - (1 << 32))     # how Windows reports it: unsigned, or signed
SLOW_USB = "noreconnect"       # ctx.state key: this run keeps every BROM session off high-speed USB
SLOW_TITLE = " (slow USB: it takes several times longer)"
# Timed in issue 16's second log: the whole-disk backup read at 756 KB/s and took 3 h 3 min.
SLOW_REASON = ("mtkclient crashed while it switched the clock to high-speed USB, which happens on some Windows "
               "PCs. Nothing was written. From now on the tool skips that switch: everything still works, but "
               "each BROM job takes several times longer (the whole-disk backup takes about 3 hours)")


def crashed_at_reconnect(code, text: str) -> bool:
    """mtkclient died (not a USB error it reported) while switching to high-speed USB."""
    return code in ACCESS_VIOLATION and reconnect_pending(text)


def command_line(commands: list[str], slow: bool) -> list[str]:
    """mtkclient's arguments. --noreconnect goes where mtkclient reads it: before `multi` (its sub-parser
    doesn't know the option), after a single command (whose sub-parser would reset it to off otherwise)."""
    if len(commands) > 1:
        return (["--noreconnect"] if slow else []) + ["multi", ";".join(commands)]
    return commands[0].split() + (["--noreconnect"] if slow else [])


def assert_safe(command: str) -> None:
    words = command.split()
    if not words:
        raise ForbiddenCommand("refusing an empty mtkclient command")
    if words[0] in READS:
        return
    if words[0] == "w" and len(words) == 3 and words[1] not in NEVER_WRITE:
        return
    raise ForbiddenCommand(f"refusing: mtk {command}")


def _python(ctx) -> list:
    return [*uv_python(uv_path(ctx), *[a for p in PACKAGES for a in ("--with", p)])]


def script(ctx) -> Path:
    return next(Path(fetch("mtkclient", ctx)).glob("mtkclient-*")) / "mtk.py"


def prepare(ctx) -> None:
    """Fetch mtkclient and its packages now, so nothing downloads while the clock waits in BROM."""
    script(ctx)
    with ctx.ui.busy("Setting up mtkclient's packages"):
        ctx.runner.run([*_python(ctx), "-c", "import usb, Cryptodome, Crypto, unicorn, capstone"],
                       timeout=1800)


NEXT_SESSION = ("Now unplug the clock's round power plug: it goes into BROM mode once more, this time to write. Wait "
                "3 seconds, then do the steps below.")
STALE = ("The clock is still held by the last try. Unplug its round power plug, wait 3 seconds, then do the "
         "steps below.")

# Issue 16 (second log): after mtkclient crashed, the clock stayed held by that session's download agent, and
# Windows' watcher didn't see it, so the tool never asked for the unplug. Each next try ended within 1.5 s with only
# this line, and used up one of the tries. Only unplugging frees the clock.
HELD = "Please disconnect, start mtkclient and reconnect"
WAITING = "Waiting for PreLoader VCOM"   # mtkclient's first word when the clock is free: it waits for BROM
HELD_RETRY = 2                 # seconds between starts of mtkclient while the clock is held
WAITING_AFTER = 8              # still running this long, without HELD: the clock is free
HELD_CAP = 20 * 60
HELD_TIMEOUT = ("The clock stayed held by an earlier mtkclient session for 20 minutes: it wasn't unplugged. "
                "Unplug the clock's round power plug, wait 3 seconds, and run the same command again. Nothing "
                "was written to the clock.")


def why_failed(text: str) -> str:
    """The reason an attempt failed, in words (e2e run 6: retries gave none)."""
    if "flash size 0x0" in text or "Couldn't detect partition" in text:
        return "the clock was still held by the last try, so nothing could be read. Nothing was written"
    if "USBError" in text or "Errno 19" in text or "Errno 5" in text:
        if "Write:" in text or "Wrote " in text:
            # e2e run 8: a restore lost USB partway through its writes. The next try writes it all again.
            return "the USB connection dropped, with the backup partly written. The next try writes it all again"
        return "the USB connection dropped. Nothing was written"
    if not text.strip():
        return "the clock didn't reach BROM mode"
    return "mtkclient stopped early. Nothing was written"


def _ok(text: str, commands: list[str]) -> bool:
    if ("Failed to" in text or "Error: Couldn't" in text or "Traceback" in text
            or "flash size 0x0" in text):    # a leftover download agent reads 0 bytes (e2e run 6)
        return False
    for c in commands:
        word = c.split()[0]
        if word in ("rf", "ro", "r") and "Dumped" not in text:
            return False
        if word == "w" and f"Wrote {c.split()[2]}" not in text:
            return False
    return True


def release_stale(ctx, sleep=time.sleep, message: str = STALE) -> bool:
    """A clock still in BROM or held by mtkclient's download agent from a stopped or failed session
    (0e8d:2001) makes the next session read nothing. Only unplugging it frees it (e2e run 6).
    True when it asked for the unplug."""
    try:
        mode = current(ctx)
    except Exception:
        return False
    if mode in (Mode.DA, Mode.BROM, Mode.PRELOADER):
        ctx.ui.physical(message)
        with ctx.ui.busy("Waiting for the clock's power to be unplugged") as job:
            while current(ctx) != Mode.NONE:
                sleep(0.5)
            job.done("The clock is unplugged")
        return True
    return False


def run_in_brom(ctx, commands: list[str], *, cwd: Path, title: str, prompt: str = BROM_PROMPT,
                sleep=time.sleep, timeout: float = 4 * 3600, weights: list[int] | None = None,
                held_message: str = STALE) -> str:
    """Start mtkclient with `commands` (one session), ask for BROM, and show progress
    until it's done. A failed attempt (the preloader, a stale BROM) is retried with a
    fresh power-cycle; nothing is written in a failed attempt before the DA takes over."""
    for c in commands:
        assert_safe(c)
    windrivers.check_brom_driver(ctx, ctx.state.get("platform"))   # Windows: UsbDk, before the clock is asked for
    cwd = Path(cwd)
    cwd.mkdir(parents=True, exist_ok=True)
    base = [*_python(ctx), "-c", MTK_SHIM, script(ctx)]
    logger = ctx.state.get("log")
    log = cwd / "mtk-output.txt"
    attempt = 1
    held = False          # the clock is still held by an earlier session: wait for the unplug first
    stale_shown = False   # the unplug was asked for already: once is enough
    while True:
        slow = bool(ctx.state.get(SLOW_USB))
        args = [*base, *command_line(commands, slow)]
        if held:
            # mtkclient itself is the only one that sees the held clock on Windows: start it again until it no
            # longer says so. That free session then waits for BROM, as on a first try.
            proc = _until_unplugged(ctx, args, log, cwd, sleep)
            held = False
            steps = prompt
        else:
            # The first try may follow a session that ended normally (restore reads, then writes): its
            # own words then (e2e run 7: "still held by the last try" read as a failure).
            message = held_message if attempt == 1 else STALE
            unplugged = release_stale(ctx, sleep, message)
            stale_shown = unplugged
            # Its own words already said what this session is for: the plain steps then, not "BROM mode again,
            # this time to write" a second time (review of the run 7 fixes).
            steps = BROM_PROMPT if unplugged and message is not STALE else prompt
            proc = ctx.runner.spawn(args, out_file=log, cwd=cwd, env=helper_env(ctx.paths.cache))
        try:
            ctx.ui.physical(steps)
            ctx.ui.status("waiting for BROM")
            text = _follow(ctx, proc, log, title + (SLOW_TITLE if slow else ""), sleep, timeout, commands, steps,
                           weights)
        except MtkFailed:
            # The output so far tells why (e2e run 7: a USB pull was reported as "didn't reach BROM").
            try:
                text = log.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
        except BaseException:
            stop(proc)
            ctx.runner.finished(proc)
            raise
        if proc.returncode == 0 and _ok(text, commands):
            return text
        if "error: " in text and "usage:" in text:
            # mtkclient refused the command line itself: retrying can't help.
            raise MtkFailed("mtkclient didn't accept its command. Please report this, with the log.")
        if HELD in text:
            # Not a try: the clock was never free for this one (issue 16).
            if logger:
                logger.info("BROM attempt %d of %d: the clock is still held by an earlier mtkclient session",
                            attempt, TRIES)
            if not stale_shown:
                ctx.ui.redraw()
                ctx.ui.physical(STALE)
                stale_shown = True
            held = True
            continue
        crashed = not slow and crashed_at_reconnect(proc.returncode, text)
        if crashed:
            ctx.state[SLOW_USB] = True
            reason = SLOW_REASON
        else:
            reason = why_failed(text)
        if logger:
            logger.info("BROM attempt %d of %d failed: %s", attempt, TRIES, reason)
        if attempt == TRIES:
            raise MtkFailed(f"mtkclient didn't finish after {TRIES} tries (the last time: {reason}). The last "
                            "lines of its output are in the log.")
        ctx.ui.redraw()       # a fresh screen: no old "Clock mode" lines (e2e run 6)
        ctx.ui.keep(f"That didn't take: {reason}. Try {attempt + 1} of {TRIES}, from the start:")
        attempt += 1
        if crashed:
            # The crashed session leaves the clock held, and Windows' watcher may not see it (issue 16): ask for
            # the unplug now, then wait for it as for a held clock.
            ctx.ui.physical(STALE)
            stale_shown = held = True


def _until_unplugged(ctx, args, log: Path, cwd: Path, sleep):
    """Start mtkclient every HELD_RETRY seconds, quietly, while it says the clock is held, and return the first
    session that doesn't: the clock was unplugged, and it waits for BROM. MtkFailed after HELD_CAP."""
    logger = ctx.state.get("log")
    if logger:
        logger.info("Waiting for the held clock to be unplugged: starting mtkclient again every %d s until it no "
                    "longer says \"%s\" (these runs aren't logged)", HELD_RETRY, HELD)
    start = time.monotonic()
    starts = 0
    with ctx.ui.busy("Waiting for the clock's power to be unplugged") as job:
        while True:
            starts += 1
            proc = ctx.runner.spawn(args, out_file=log, cwd=cwd, env=helper_env(ctx.paths.cache), quiet=True)
            began = time.monotonic()
            try:
                while (proc.poll() is None and WAITING not in _read(log)
                       and time.monotonic() - began < WAITING_AFTER):
                    sleep(0.25)
            except BaseException:
                stop(proc)
                ctx.runner.finished(proc, quiet=True)
                raise
            if proc.poll() is None or HELD not in _read(log):
                job.done("The clock is unplugged")
                if logger:
                    logger.info("The clock is free after %d starts of mtkclient: $ %s", starts,
                                " ".join(str(a) for a in args[args.index(MTK_SHIM) + 2:]))
                return proc
            ctx.runner.finished(proc, quiet=True)
            if time.monotonic() - start >= HELD_CAP:
                raise MtkFailed(HELD_TIMEOUT)
            sleep(HELD_RETRY)


def _guarded(ctx, sleep, seconds, state) -> None:
    """Sleep, but a single Ctrl-C (often meant as copy) only asks: a second one within 5 seconds stops."""
    try:
        sleep(seconds)
    except KeyboardInterrupt:
        now = time.monotonic()
        if now - state.get("ctrl_c", -99.0) < 5:
            raise
        state["ctrl_c"] = now
        ctx.ui.say("Press Ctrl-C again within 5 seconds to stop. (To copy text from the terminal, use "
                   "Ctrl+Shift+C.)")


def _follow(ctx, proc, log: Path, title: str, sleep, timeout: float, commands, prompt: str,
            weights=None) -> str:
    start = time.monotonic()
    last = None
    hinted = nothing_hinted = False
    brom_at = None        # when BROM was last seen
    brom_first = None     # when BROM was first seen
    took_over = False     # mtkclient has the clock: its download agent on USB, or its handshake in its output
    windows = windrivers.is_windows(ctx.state.get("platform"))
    reprompts = 1
    guard: dict = {}
    while proc.poll() is None:
        text = _read(log)
        if windows and no_driver(text):
            # libusb lists the clock but can't open it: retrying can't help (issue 1).
            windrivers.log_usb_devices(ctx, ctx.state.get("platform"))
            raise windrivers.UsbDkMissing(windrivers.USBDK_NOT_WORKING)
        if connected(text):
            # On Windows the USB watcher may not see the download agent while UsbDk holds the clock, so
            # mtkclient's own word counts too: never the unplug hint once it's connected.
            took_over = True
            if last != Mode.DA.value:
                ctx.ui.status(Mode.DA.value)
                last = Mode.DA.value
            break
        try:
            mode = current(ctx)
        except UsbNoPermission:
            stop(proc)
            ctx.runner.finished(proc)
            raise
        except Exception:
            mode = None
        if mode is not None and mode.value != last:
            ctx.ui.status(mode.value)
            if mode == Mode.BROM:
                # mtkclient has the clock once BROM shows: the buttons can go now (e2e run 4).
                ctx.ui.say("Found BROM. Let go of the buttons. Leave the clock plugged in while it connects.")
            last = mode.value
        if mode == Mode.PRELOADER and not hinted:
            ctx.ui.say(PRELOADER_HINT)
            hinted = True
            stop(proc)   # mtkclient's preloader path fails on this clock: start again
            break
        if mode == Mode.DA:
            took_over = True
            break
        waited = time.monotonic() - start
        if mode == Mode.BROM:
            brom_at = time.monotonic()
            brom_first = brom_first or brom_at
        if (windows and brom_first is not None and not nothing_hinted
                and time.monotonic() - brom_first >= NO_CONNECT_AFTER):
            # BROM showed, but no handshake: on Windows that's the driver, not the buttons (issue 1).
            ctx.ui.say(windrivers.NO_CONNECT)
            windrivers.log_usb_devices(ctx, ctx.state.get("platform"))
            nothing_hinted = True
        # A short gap after BROM is the handover to the download agent, not a miss (e2e run 7); a long one
        # means the buttons were let go and the clock started normally, which is what the hint is for.
        if brom_at is None:
            nothing_long = waited > HINT_AFTER
        else:
            nothing_long = time.monotonic() - brom_at >= STARTED_AFTER
        if mode == Mode.NONE and not nothing_hinted and nothing_long:
            ctx.ui.say(NOTHING_HINT)
            nothing_hinted = True
        if waited > REPROMPT_AFTER * reprompts:
            ctx.ui.redraw()
            ctx.ui.physical(prompt)
            ctx.ui.say("Still waiting. Do the steps above whenever you're ready, or press Ctrl-C to stop.")
            reprompts += 1
        if waited > timeout:
            stop(proc)
            break
        _guarded(ctx, sleep, 0.25, guard)
    if proc.poll() is None and took_over:
        ctx.ui.say("Connected. Leave the clock plugged in until this finishes.")
        stalled_since = None
        with ctx.ui.busy(title) as job:
            while proc.poll() is None:
                if reconnect_pending(_read(log)):
                    stalled_since = stalled_since if stalled_since is not None else time.monotonic()
                    if time.monotonic() - stalled_since >= RECONNECT_STALL:
                        windrivers.log_usb_devices(ctx, ctx.state.get("platform"))
                        raise ReconnectStalled(RECONNECT_WINDOWS if windows else RECONNECT_OTHER)
                else:
                    stalled_since = None
                pct = overall(log, weights or [1] * len(commands))
                if pct is not None:
                    job.note(f"{pct:.0f}%", pct, 100)
                if time.monotonic() - start > timeout:
                    stop(proc)
                _guarded(ctx, sleep, 1, guard)
            text = ctx.runner.finished(proc)
            if proc.returncode != 0 or not _ok(text, commands):
                raise MtkFailed("mtkclient stopped with an error")
            return text
    proc.wait()
    return ctx.runner.finished(proc)


def _read(log: Path) -> str:
    try:
        return log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def overall(log: Path, weights: list[int]):
    """One bar for the whole session (e2e run 2: the bar filled once per partition): the
    commands finished so far, by size, plus the running one's own percent."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # mtkclient prints "Wrote parts/boot_a.bin to sector …" once a partition is written.
    flat = text.replace("\r", "\n")
    ends = list(re.finditer(r"(?:^|\s)(?:Wrote|Dumped) \S", flat))
    finished = min(len(ends), len(weights))
    # Only a percent printed after the last finished partition belongs to the running one: the
    # finished one's own "100.0%" just before its Wrote line flashed the bar to ~100% (e2e run 4).
    current_part = flat[ends[-1].end():] if ends else flat
    found = _PROGRESS.findall(current_part)
    pct = (float(found[-1]) if found else 0.0) if finished < len(weights) else 100.0
    total = sum(weights) or 1
    return 100 * (sum(weights[:finished]) + (weights[finished] * (pct or 0) / 100
                                             if finished < len(weights) else 0)) / total


def _last_percent(log: Path):
    try:
        with open(log, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 4096))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    found = _PROGRESS.findall(tail)
    return float(found[-1]) if found else None
