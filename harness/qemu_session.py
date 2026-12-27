"""Persistent ESP32-S3 QEMU session the harness can drive.

Stdlib only. Reuses qemu-shot.sh boot pieces: merge-bin, default eFuse,
octal PSRAM flag, SDL dummy display, monitor screendump. Serial is a
Unix socket server with wait=on so boot output is not lost. QEMU stays
up until stop().
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any


class QemuSessionError(RuntimeError):
    pass


class QemuSession:
    def __init__(
        self,
        project_dir: str | Path,
        work_dir: str | Path,
        log: Any = None,
        idf_path: str | Path | None = None,
        run_as: str | None = None,
        env: dict[str, str] | None = None,
        enable_nic: bool = True,
    ) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.work_dir = Path(work_dir).resolve()
        self.log = log
        self.run_as = run_as
        self.child_env = env
        self.enable_nic = enable_nic
        self.pgid: int | None = None
        env_idf = None if env is None else env.get("IDF_PATH")
        self.idf_path = Path(idf_path or env_idf or os.environ.get("IDF_PATH", "/opt/esp/idf"))
        self.build_dir = self.project_dir / "build"
        self.flash_img = self.work_dir / "qemu_flash.bin"
        self.efuse_img = self.work_dir / "qemu_efuse.bin"
        self.serial_sock_path = self.work_dir / "serial.sock"
        self.monitor_sock_path = self.work_dir / "monitor.sock"
        self.serial_log_path = self.work_dir / "serial.log"
        self.stdout_path = self.work_dir / "qemu.stdout"
        self.stderr_path = self.work_dir / "qemu.stderr"
        self.cmd_path = self.work_dir / "qemu.cmd"
        self.proc: subprocess.Popen[bytes] | None = None
        self.qemu_pid: int | None = None
        self.serial_sock: socket.socket | None = None
        self.monitor_sock: socket.socket | None = None
        self._serial_buf = bytearray()
        self._serial_lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._reader_stop = threading.Event()
        self._log_step_id: int | None = None
        self._started = False
        self._stdout_file = None
        self._stderr_file = None

    def start(self, timeout: float = 30.0) -> None:
        started = time.monotonic()
        try:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            self._prepare_images()
            cmd = self._qemu_cmd()
            self.cmd_path.write_text(" ".join(cmd) + "\n", encoding="utf-8")
            env = dict(self.child_env) if self.child_env is not None else os.environ.copy()
            env["SDL_VIDEODRIVER"] = env.get("SDL_VIDEODRIVER", "dummy")
            if self.run_as:
                env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
            self._stdout_file = open(self.stdout_path, "wb")
            self._stderr_file = open(self.stderr_path, "wb")
            stdout = self._stdout_file
            stderr = self._stderr_file
            popen_kwargs: dict[str, Any] = {
                "stdout": stdout,
                "stderr": stderr,
                "env": env,
            }
            launch = cmd
            if self.run_as:
                import pwd

                info = pwd.getpwnam(self.run_as)
                launch = [
                    sys.executable,
                    "-m",
                    "harness.pocket_exec",
                    "--cwd",
                    str(self.work_dir),
                    "--drop-user",
                    "1",
                    "--seccomp",
                    "0" if self.enable_nic else "1",
                    "--uid",
                    str(info.pw_uid),
                    "--gid",
                    str(info.pw_gid),
                    "--",
                    *cmd,
                ]
                popen_kwargs["start_new_session"] = True
                self._chown_work_dir_to_run_as()
            self.proc = subprocess.Popen(launch, **popen_kwargs)
            self.qemu_pid = self.proc.pid
            if self.run_as:
                self.pgid = self.proc.pid
            self._connect_serial(timeout)
            self._connect_monitor(timeout)
            self._reader_stop.clear()
            self._reader = threading.Thread(target=self._read_serial_loop, daemon=True)
            self._reader.start()
            if self.log is not None:
                self._log_step_id = self.log.begin_step("qemu")
            self._started = True
            self._log_tool("start", started, "qemu started", 0)
        except Exception as exc:
            self._log_tool("start", started, str(exc), 1)
            self.stop()
            raise

    def wait_for(self, pattern: str, timeout: float, since: int = 0) -> str:
        started = time.monotonic()
        deadline = started + timeout
        matcher = _line_matcher(pattern)
        try:
            while time.monotonic() < deadline:
                self._raise_if_dead()
                self._raise_if_crashed()
                text = self.read_serial_since(since)
                for line in _iter_complete_lines(text):
                    if matcher(line):
                        self._log_tool(
                            f"wait_for {pattern!r} since={since}",
                            started,
                            line,
                            0,
                        )
                        return line
                time.sleep(0.05)
            self._raise_if_crashed()
            raise QemuSessionError(
                f"timeout waiting for line {pattern!r} after {timeout}s"
            )
        except Exception as exc:
            self._log_tool(f"wait_for {pattern!r} since={since}", started, str(exc), 1)
            raise

    def send_serial(self, line: str) -> int:
        started = time.monotonic()
        mark = self.serial_mark()
        try:
            if self.serial_sock is None:
                raise QemuSessionError("serial socket is not connected")
            payload = line if line.endswith("\n") else line + "\n"
            self.serial_sock.sendall(payload.encode("utf-8"))
            self._log_tool(f"send_serial {line!r}", started, f"mark={mark}", 0)
            return mark
        except Exception as exc:
            self._log_tool(f"send_serial {line!r}", started, str(exc), 1)
            raise

    def tap(self, x: int, y: int) -> int:
        return self.send_serial(f"tap {int(x)} {int(y)}")

    def screenshot(self, dest: str | Path | None = None) -> bytes:
        started = time.monotonic()
        ppm_path = self.work_dir / "shot.ppm"
        png_path = Path(dest) if dest is not None else self.work_dir / "shot.png"
        try:
            if ppm_path.exists():
                ppm_path.unlink()
            self._monitor_cmd(f"screendump {ppm_path}", timeout=5.0)
            wait_until = time.monotonic() + 5.0
            while time.monotonic() < wait_until:
                if ppm_path.is_file() and ppm_path.stat().st_size > 0:
                    break
                time.sleep(0.05)
            if not ppm_path.is_file() or ppm_path.stat().st_size == 0:
                raise QemuSessionError("screendump PPM was not written")
            png_path.parent.mkdir(parents=True, exist_ok=True)
            subprocess.check_call(
                ["ffmpeg", "-y", "-i", str(ppm_path), str(png_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            data = png_path.read_bytes()
            if not data:
                raise QemuSessionError("PNG was empty")
            if self.log is not None:
                self.log.screenshot(
                    png_bytes=data,
                    trigger="qemu_session",
                    task_id="qemu",
                )
            self._log_tool("screenshot", started, f"{len(data)} bytes", 0)
            return data
        except Exception as exc:
            self._log_tool("screenshot", started, str(exc), 1)
            raise

    def read_serial_since(self, mark: int) -> str:
        with self._serial_lock:
            data = bytes(self._serial_buf[mark:])
        return data.decode("utf-8", errors="replace")

    def serial_mark(self) -> int:
        with self._serial_lock:
            return len(self._serial_buf)

    def stop(self) -> None:
        started = time.monotonic()
        try:
            self._reader_stop.set()
            if self.monitor_sock is not None:
                try:
                    self.monitor_sock.sendall(b"quit\n")
                except OSError:
                    pass
            if self.proc is not None and self.proc.poll() is None:
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and self.proc.poll() is None:
                    time.sleep(0.1)
                if self.proc.poll() is None and self.qemu_pid is not None:
                    try:
                        if self.pgid is not None:
                            os.killpg(self.pgid, 15)
                        else:
                            os.kill(self.qemu_pid, 15)
                    except OSError:
                        pass
                    try:
                        self.proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            if self.pgid is not None:
                                os.killpg(self.pgid, 9)
                            else:
                                os.kill(self.qemu_pid, 9)
                        except OSError:
                            pass
                        self.proc.wait(timeout=2)
            self._close_sockets()
            if self._reader is not None:
                self._reader.join(timeout=1.0)
            self._started = False
            self._log_tool("stop", started, "qemu stopped", 0)
        except Exception as exc:
            self._log_tool("stop", started, str(exc), 1)
            raise

    def _prepare_images(self) -> None:
        flash_args = self.build_dir / "flash_args"
        desc_path = self.build_dir / "project_description.json"
        qemu_ext = self.idf_path / "tools" / "idf_py_actions" / "qemu_ext.py"
        if not flash_args.is_file() or not desc_path.is_file():
            raise QemuSessionError(f"no built project in {self.project_dir}")
        if not qemu_ext.is_file():
            raise QemuSessionError(f"missing {qemu_ext}")
        sys.path.insert(0, str(self.idf_path / "tools"))
        from idf_py_actions.qemu_ext import QEMU_TARGETS
        from idf_py_actions.tools import get_sdkconfig_value

        desc = json.loads(desc_path.read_text(encoding="utf-8"))
        target = desc["target"]
        info = QEMU_TARGETS[target]
        flash_size = get_sdkconfig_value(desc["config_file"], "CONFIG_ESPTOOLPY_FLASHSIZE")
        self._target = target
        self._qemu_prog = info.qemu_prog
        self._qemu_args = info.qemu_args
        self._octal = bool(get_sdkconfig_value(desc["config_file"], "CONFIG_SPIRAM_MODE_OCT"))
        merge_cmd = [
            sys.executable,
            "-m",
            "esptool",
            f"--chip={target}",
            "merge-bin",
            f"--output={self.flash_img}",
            f"--pad-to-size={flash_size}",
            "@flash_args",
        ]
        merge_kwargs: dict[str, Any] = {"cwd": self.build_dir}
        if self.child_env is not None:
            merge_kwargs["env"] = self.child_env
        if self.run_as:
            merge_kwargs["user"] = self.run_as
            merge_kwargs["group"] = self.run_as
        subprocess.check_call(merge_cmd, **merge_kwargs)
        self.efuse_img.write_bytes(info.default_efuse)

    def _qemu_cmd(self) -> list[str]:
        cmd = [self._qemu_prog]
        cmd.extend(self._qemu_args.split())
        cmd.extend(["-drive", f"file={self.flash_img},if=mtd,format=raw"])
        cmd.extend(["-drive", f"file={self.efuse_img},if=none,format=raw,id=efuse"])
        cmd.extend(
            [
                "-global",
                f"driver=nvram.{self._target}.efuse,property=drive,value=efuse",
            ]
        )
        cmd.extend(
            [
                "-global",
                f"driver=timer.{self._target}.timg,property=wdt_disable,value=true",
            ]
        )
        if self._octal:
            cmd.extend(
                ["-global", "driver=ssi_psram,property=is_octal,value=true"]
            )
        if self.enable_nic:
            cmd.extend(["-nic", "user,model=open_eth"])
        cmd.extend(["-display", "sdl"])
        cmd.extend(
            [
                "-chardev",
                f"socket,id=serial0,path={self.serial_sock_path},server=on,wait=on",
            ]
        )
        cmd.extend(["-serial", "chardev:serial0"])
        cmd.extend(
            [
                "-chardev",
                f"socket,id=monitor0,path={self.monitor_sock_path},server=on,wait=on",
            ]
        )
        cmd.extend(["-mon", "chardev=monitor0,mode=readline"])
        return cmd

    def _connect_serial(self, timeout: float) -> None:
        self.serial_sock = _connect_unix(
            self.serial_sock_path, timeout, self.proc, self._dead_error
        )

    def _connect_monitor(self, timeout: float) -> None:
        self.monitor_sock = _connect_unix(
            self.monitor_sock_path, timeout, self.proc, self._dead_error
        )
        self.monitor_sock.settimeout(5.0)

    def _read_serial_loop(self) -> None:
        assert self.serial_sock is not None
        self.serial_sock.settimeout(0.2)
        with open(self.serial_log_path, "ab") as log_file:
            while not self._reader_stop.is_set():
                try:
                    chunk = self.serial_sock.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not chunk:
                    break
                with self._serial_lock:
                    self._serial_buf.extend(chunk)
                log_file.write(chunk)
                log_file.flush()

    def _monitor_cmd(self, command: str, timeout: float) -> None:
        if self.monitor_sock is None:
            raise QemuSessionError("monitor socket is not connected")
        self.monitor_sock.settimeout(timeout)
        self.monitor_sock.sendall((command + "\n").encode("ascii"))
        try:
            self.monitor_sock.recv(4096)
        except OSError:
            pass

    def _chown_work_dir_to_run_as(self) -> None:
        import pwd

        if not self.run_as:
            return
        info = pwd.getpwnam(self.run_as)
        os.chown(self.work_dir, info.pw_uid, info.pw_gid, follow_symlinks=False)
        for child in self.work_dir.iterdir():
            os.chown(child, info.pw_uid, info.pw_gid, follow_symlinks=False)

    def _stderr_tail(self, lines: int = 40) -> str:
        if self._stderr_file is not None:
            try:
                self._stderr_file.flush()
            except OSError:
                pass
        try:
            text = self.stderr_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        tail = text.splitlines()[-lines:]
        return "\n".join(tail)

    def _dead_error(self, message: str) -> QemuSessionError:
        tail = self._stderr_tail()
        if tail:
            return QemuSessionError(f"{message}\n{tail}")
        return QemuSessionError(message)

    def _raise_if_dead(self) -> None:
        if self.proc is not None and self.proc.poll() is not None:
            raise self._dead_error(f"QEMU exited with code {self.proc.returncode}")

    def _raise_if_crashed(self) -> None:
        text = self.read_serial_since(0)
        if not serial_has_crash(text):
            return
        report = decode_crash_backtrace(text, self._elf_path())
        crash_path = self.work_dir / "crash.txt"
        crash_path.write_text(report, encoding="utf-8")
        raise QemuSessionError("firmware crashed\n" + report)

    def _elf_path(self) -> Path | None:
        desc_path = self.build_dir / "project_description.json"
        if desc_path.is_file():
            desc = json.loads(desc_path.read_text(encoding="utf-8"))
            app_elf = desc.get("app_elf")
            if app_elf:
                path = self.build_dir / app_elf
                if path.is_file():
                    return path
            project_name = desc.get("project_name")
            if project_name:
                path = self.build_dir / f"{project_name}.elf"
                if path.is_file():
                    return path
        matches = sorted(self.build_dir.glob("*.elf"))
        return matches[0] if matches else None

    def _close_sockets(self) -> None:
        for sock in (self.serial_sock, self.monitor_sock):
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        self.serial_sock = None
        self.monitor_sock = None

    def _log_tool(
        self, command: str, started: float, output: str, exit_code: int
    ) -> None:
        if self.log is None or self._log_step_id is None:
            return
        duration_ms = int((time.monotonic() - started) * 1000)
        self.log.tool_call(
            self._log_step_id,
            tool_name="qemu_session",
            command=command,
            duration_ms=duration_ms,
            output=output,
            exit_code=exit_code,
        )


def _connect_unix(
    path: Path,
    timeout: float,
    proc: subprocess.Popen[bytes] | None,
    dead_error=None,
) -> socket.socket:
    deadline = time.monotonic() + timeout
    last_error: Exception | None = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            message = f"QEMU exited before {path.name} was ready"
            if dead_error is not None:
                raise dead_error(message)
            raise QemuSessionError(message)
        if path.exists():
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                sock.connect(str(path))
                return sock
            except OSError as exc:
                last_error = exc
                sock.close()
        time.sleep(0.05)
    raise QemuSessionError(f"could not connect to {path}: {last_error}")


def _line_matcher(pattern: str):
    if pattern.startswith("^"):
        regex = re.compile(pattern)
        return lambda line: regex.fullmatch(line) is not None
    return lambda line: line == pattern


def _iter_complete_lines(text: str):
    parts = text.split("\n")
    for raw in parts[:-1]:
        yield raw[:-1] if raw.endswith("\r") else raw


def serial_has_crash(text: str) -> bool:
    for raw in text.splitlines():
        line = raw[:-1] if raw.endswith("\r") else raw
        if "Guru Meditation" in line or "Rebooting..." in line:
            return True
    return False


def parse_backtrace_pcs(text: str) -> list[str]:
    for raw in text.splitlines():
        line = raw[:-1] if raw.endswith("\r") else raw
        if "Backtrace:" not in line:
            continue
        payload = line.split("Backtrace:", 1)[1]
        pcs = []
        for token in payload.split():
            if ":" not in token:
                continue
            pc = token.split(":", 1)[0]
            if pc.startswith("0x"):
                pcs.append(pc)
        return pcs
    return []


def decode_crash_backtrace(text: str, elf_path: Path | None) -> str:
    pcs = parse_backtrace_pcs(text)
    lines = ["firmware crashed", f"pc_count={len(pcs)}", "pcs: " + " ".join(pcs)]
    if not pcs:
        lines.append("no Backtrace line found")
        return "\n".join(lines) + "\n"
    if elf_path is None or not elf_path.is_file():
        lines.append("ELF missing; raw PC list only")
        return "\n".join(lines) + "\n"
    cmd = [
        "xtensa-esp32s3-elf-addr2line",
        "-pfiaC",
        "-e",
        str(elf_path),
        *pcs,
    ]
    try:
        decoded = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        lines.append(f"addr2line failed: {exc}")
        return "\n".join(lines) + "\n"
    lines.append(decoded.rstrip())
    return "\n".join(lines) + "\n"
