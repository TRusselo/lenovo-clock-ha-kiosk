"""Every external command goes through a Runner, so tests can use a fake."""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Result:
    code: int
    out: str


class CommandFailed(Exception):
    def __init__(self, args, result: Result):
        self.args_ = [str(a) for a in args]
        self.result = result
        super().__init__(f"command failed ({result.code}): {' '.join(self.args_)}\n{result.out.strip()}")


class RealRunner:
    """Runs commands and writes each one, with its exit code and output, to the
    run log (redacted). log_output=False keeps a command's output out of the log,
    for reads that return secrets."""

    def __init__(self, logger=None):
        self.logger = logger

    def run(self, args, *, check=True, timeout=60, env=None, log_output=True, cwd=None) -> Result:
        argv = [str(a) for a in args]
        if self.logger:
            self.logger.info("$ %s", " ".join(argv))
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL, timeout=timeout, env=env, cwd=cwd)
        result = Result(p.returncode, p.stdout.decode("utf-8", "replace"))
        if self.logger:
            shown = result.out.strip()[-4000:] if log_output else "(output not logged)"
            self.logger.info("exit %d\n%s", result.code, shown)
        if check and result.code != 0:
            raise CommandFailed(args, result)
        return result

    def spawn(self, args, *, out_file, cwd=None, env=None, quiet=False):
        """Start a long command in the background (mtkclient, which must already be
        waiting when the clock enters BROM), its output going to out_file. The caller
        polls it, and calls finished() when it ends, to put the output in the run log.
        quiet: not in the log (mtkclient started again and again while a held clock waits
        to be unplugged: one line each time, not the whole command)."""
        argv = [str(a) for a in args]
        if self.logger and not quiet:
            self.logger.info("$ %s", " ".join(argv))
        f = open(out_file, "wb")
        # Its own session: a Ctrl-C in the terminal (often meant as copy) reaches only this tool,
        # which asks before stopping, instead of killing a 35-minute backup outright (e2e run 6).
        # (start_new_session does nothing for this on Windows, where a console Ctrl-C reaches every
        # process on the console unless it's in its own process group.)
        extra = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if sys.platform.startswith("win")
                 else {"start_new_session": True})
        p = subprocess.Popen(argv, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             cwd=cwd, env=env, **extra)
        p.out_file = f
        return p

    def finished(self, proc, quiet=False) -> str:
        proc.out_file.close()
        text = open(proc.out_file.name, "rb").read().decode("utf-8", "replace")
        if self.logger and not quiet:
            self.logger.info("exit %s\n%s", proc.returncode, condensed(text))
        return text


def condensed(text: str, limit: int = 40000) -> str:
    """A background command's whole output for the log, minus its progress bar: mtkclient redraws
    that with \\r, so only the last state of each line is kept, and of a run of progress lines only the
    last. Every other line stays (issue 1: the reason mtkclient waited was cut off). A very long
    output keeps its start and its end."""
    lines = [l.rsplit("\r", 1)[-1] for l in text.splitlines()]
    kept: list[str] = []
    for line in lines:
        if kept and line.startswith("Progress:") and kept[-1].startswith("Progress:"):
            kept[-1] = line
        else:
            kept.append(line)
    out = "\n".join(kept)
    if len(out) > limit:
        out = out[:limit // 4] + "\n[... cut ...]\n" + out[-(limit * 3 // 4):]
    return out


def platform_id() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def platform_arch() -> str:
    """e.g. linux-x86_64, darwin-arm64, windows-x86_64 (Windows on ARM runs x86_64 builds)."""
    import platform
    m = platform.machine().lower()
    if m in ("amd64", "x86_64", "x64"):
        arch = "x86_64"
    elif m in ("arm64", "aarch64"):
        arch = "arm64" if platform_id() == "darwin" else "aarch64"
    else:
        arch = m
    if platform_id() == "windows":
        arch = "x86_64"
    return f"{platform_id()}-{arch}"


@dataclass
class Tools:
    adb: Path
    fastboot: Path

    @classmethod
    def locate(cls, cache: Path) -> "Tools":
        """Google's platform-tools, as downloads.fetch('platform-tools-<os>') unpacks them."""
        d = Path(cache) / f"platform-tools-{platform_id()}" / "platform-tools"
        exe = ".exe" if platform_id() == "windows" else ""
        return cls(adb=d / f"adb{exe}", fastboot=d / f"fastboot{exe}")


def stop(proc) -> None:
    """Stop a helper from spawn() and everything it started. mtkclient runs as uv's child, and killing uv
    alone left it running (issue 1: on Windows it kept the backup file open; checked on Linux with uv 0.11.7).
    spawn() starts each helper in its own session (process group on Windows), so the whole group goes.
    Anything else, such as a test's stand-in, is only asked to stop: its pid may be another process's."""
    if isinstance(proc, subprocess.Popen) and proc.poll() is None:
        try:
            if sys.platform.startswith("win"):
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=30)
            else:
                import os
                import signal
                os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, subprocess.SubprocessError):
            pass
    proc.kill()
