"""Drop to user pocket, optionally install a no-inet seccomp filter, then exec."""

from __future__ import annotations

import argparse
import ctypes
import os
import sys


PR_SET_NO_NEW_PRIVS = 38
PR_SET_SECCOMP = 22
SECCOMP_MODE_FILTER = 2
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ALLOW = 0x7FFF0000
SECCOMP_RET_ERRNO = 0x00050000
EPERM = 1
AF_INET = 2
AF_INET6 = 10
X32_SYSCALL_BIT = 0x40000000

AUDIT_ARCH_X86_64 = 0xC000003E
AUDIT_ARCH_AARCH64 = 0xC00000B7

SYS_SOCKET = {
    "x86_64": 41,
    "aarch64": 198,
}
SYS_IO_URING_SETUP = 425
SYS_IO_URING_ENTER = 426
SYS_IO_URING_REGISTER = 427


class SockFilter(ctypes.Structure):
    _fields_ = [
        ("code", ctypes.c_ushort),
        ("jt", ctypes.c_ubyte),
        ("jf", ctypes.c_ubyte),
        ("k", ctypes.c_uint),
    ]


class SockFprog(ctypes.Structure):
    _fields_ = [
        ("len", ctypes.c_ushort),
        ("filter", ctypes.POINTER(SockFilter)),
    ]


def install_no_inet_seccomp() -> None:
    machine = os.uname().machine
    if machine in {"x86_64", "amd64"}:
        sys_socket = SYS_SOCKET["x86_64"]
        audit_arch = AUDIT_ARCH_X86_64
    elif machine in {"aarch64", "arm64"}:
        sys_socket = SYS_SOCKET["aarch64"]
        audit_arch = AUDIT_ARCH_AARCH64
    else:
        raise RuntimeError(f"seccomp fallback does not support arch {machine}")

    # 0  ld arch
    # 1  jeq expected arch, else kill
    # 2  ld nr
    # 3  jset x32 bit, kill
    # 4  jeq io_uring_setup, deny
    # 5  jeq io_uring_enter, deny
    # 6  jeq io_uring_register, deny
    # 7  jeq socket, else allow
    # 8  ld args[0]
    # 9  jeq AF_INET, deny
    # 10 jeq AF_INET6, deny
    # 11 allow
    # 12 deny errno
    # 13 kill
    bpf_ld_w_abs = 0x20
    bpf_jmp_jeq_k = 0x15
    bpf_jmp_jset_k = 0x45
    bpf_ret_k = 0x06
    filters = (SockFilter * 14)(
        SockFilter(bpf_ld_w_abs, 0, 0, 4),
        SockFilter(bpf_jmp_jeq_k, 0, 11, audit_arch),
        SockFilter(bpf_ld_w_abs, 0, 0, 0),
        SockFilter(bpf_jmp_jset_k, 9, 0, X32_SYSCALL_BIT),
        SockFilter(bpf_jmp_jeq_k, 7, 0, SYS_IO_URING_SETUP),
        SockFilter(bpf_jmp_jeq_k, 6, 0, SYS_IO_URING_ENTER),
        SockFilter(bpf_jmp_jeq_k, 5, 0, SYS_IO_URING_REGISTER),
        SockFilter(bpf_jmp_jeq_k, 0, 3, sys_socket),
        SockFilter(bpf_ld_w_abs, 0, 0, 16),
        SockFilter(bpf_jmp_jeq_k, 2, 0, AF_INET),
        SockFilter(bpf_jmp_jeq_k, 1, 0, AF_INET6),
        SockFilter(bpf_ret_k, 0, 0, SECCOMP_RET_ALLOW),
        SockFilter(bpf_ret_k, 0, 0, SECCOMP_RET_ERRNO | EPERM),
        SockFilter(bpf_ret_k, 0, 0, SECCOMP_RET_KILL_PROCESS),
    )
    prog = SockFprog(len(filters), filters)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise RuntimeError("PR_SET_NO_NEW_PRIVS failed")
    if libc.prctl(PR_SET_SECCOMP, SECCOMP_MODE_FILTER, ctypes.byref(prog)) != 0:
        raise RuntimeError("PR_SET_SECCOMP failed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cwd", required=True)
    parser.add_argument("--drop-user", choices=("0", "1"), required=True)
    parser.add_argument("--seccomp", choices=("0", "1"), required=True)
    parser.add_argument("--uid", type=int, default=-1)
    parser.add_argument("--gid", type=int, default=-1)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("pocket_exec: missing command", file=sys.stderr)
        return 2

    os.chdir(args.cwd)
    if args.drop_user == "1":
        if args.uid < 0 or args.gid < 0:
            print("pocket_exec: uid/gid required", file=sys.stderr)
            return 2
        os.setgroups([])
        os.setgid(args.gid)
        os.setuid(args.uid)
    if args.seccomp == "1":
        install_no_inet_seccomp()
    os.execvpe(command[0], command, os.environ)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
