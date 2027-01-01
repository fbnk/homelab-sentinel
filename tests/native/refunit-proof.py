#!/usr/bin/python3
"""Diagnostic only: real systemd 255 synthetic oneshot RefUnit control.

Do not run on test01, lab01, lab02, or persistent infrastructure.
Candidate's exact definitions extracted from authenticated source; never
import or execute its entrypoint. No Sentinel units/paths are accessed.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import stat
import struct
import subprocess
import sys
import time

BLOB = "5e42cabaf4970b6dc8e96f38b98cec2552f106f0"
SIZE = 58087
SHA256 = "7231c3b33304d5dd3247638f47612e9dc4f48ae6ffa68096b667e46e3d4a24ad"
ALLOW = {"UnitReferences", "wait_inactive_success", "_EXIT_FIELDS"}
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C",
       "SYSTEMD_COLORS": "0", "SYSTEMD_PAGER": "cat"}
UNIT_DIR = Path("/run/systemd/system")
PREFIX = "hsrefproof"
MODES = ("fast", "slow", "exit1", "signal", "timeout")
PAYLOAD = r"""import json, os, signal, socket, sys, time
path, mode = sys.argv[1:]
with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
    s.settimeout(5)
    s.connect(path)
    s.sendall(json.dumps({"pid":os.getpid(),"invocation":os.environ["INVOCATION_ID"]},
                         separators=(",",":")).encode()+b"\n")
    if s.recv(1) != b"A":
        raise SystemExit(90)
if mode == "slow": time.sleep(0.5)
if mode == "timeout": time.sleep(2)
if mode == "exit1": raise SystemExit(1)
if mode == "signal": os.kill(os.getpid(),signal.SIGTERM)
"""

class SafetyError(RuntimeError):
    pass


def require(cond, marker):
    if not cond:
        raise SafetyError(marker)


def command(*args, timeout=5, check=True):
    return subprocess.run(args, cwd="/", env=ENV, check=check, timeout=timeout,
                          text=True, capture_output=True)


def ctl(*args, timeout=5, check=True):
    return command("/usr/bin/systemctl", "--system", "--no-pager", *args,
                   timeout=timeout, check=check)


def get_fields(unit, keys, *, absent=False):
    response = ctl("show", "--all", "--property="+",".join(keys), unit,
                   check=not absent)
    if absent:
        require(response.returncode in (0, 1, 4), "unexpected absent-unit query status")
    rows = response.stdout
    result = {}
    for row in rows.splitlines():
        key, sep, value = row.partition("=")
        require(sep and key in keys and key not in result, "malformed unit property")
        result[key] = value
    require(result.keys() == set(keys), "incomplete unit property")
    return result


def blob_id(data):
    return hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()


def source_definitions(source, allowed_names):
    # A bounded regular file read; SHA-1 Git identity is an additional explicit
    # pin, not a mutable checkout claim. Only the exact three definitions below
    # are compiled. No imports, guard assignments or top-level calls run.
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_size == SIZE, "source not pinned-size regular")
        data = f.read(SIZE+1)
    require(len(data) == SIZE and blob_id(data) == BLOB
            and hashlib.sha256(data).hexdigest() == SHA256, "wrong sandbox blob")
    tree = ast.parse(data)
    picked = {}
    for node in tree.body:
        name = None
        if isinstance(node, ast.ClassDef) and node.name == "UnitReferences":
            name = node.name
            require(not node.decorator_list and not node.bases and not node.keywords,
                    "unexpected class form")
        elif isinstance(node, ast.FunctionDef) and node.name == "wait_inactive_success":
            name = node.name
            require(not node.decorator_list, "unexpected function decorator")
        elif (isinstance(node, ast.Assign) and len(node.targets) == 1
              and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "_EXIT_FIELDS"):
            name = "_EXIT_FIELDS"
            ast.literal_eval(node.value)
        if name is not None:
            require(name not in picked, "duplicate definition")
            picked[name] = node
    require(set(picked) == ALLOW, "missing definition")
    diagnostics = [None, None, None]
    def diag(stage, check):
        diagnostics[:] = [stage, check, None]
    def secondary(stage, check):
        diagnostics[2] = stage, check
    def restricted_ctl(*args, timeout):
        require(len(args) == 4 and args[:2] == ("show", "--all")
                and args[2] == "--property="+",".join(ns["_EXIT_FIELDS"])
                and args[3] in allowed_names, "foreign native proof command")
        return ctl(*args, timeout=timeout)
    ns = {"SafetyError": SafetyError, "time": time, "re": re,
          "set_diagnostic_context": diag, "set_secondary_diagnostic": secondary,
          "get_diagnostic_context": lambda: tuple(diagnostics),
          "systemctl": restricted_ctl}
    code = ast.Module(body=list(picked.values()), type_ignores=[])
    exec(compile(code, "<exact-sandbox-definitions>", "exec"), ns)
    return ns, diagnostics


def validate_names(names):
    require(len(names) and len(set(names)) == len(names)
            and all(re.fullmatch(PREFIX+r"[a-f0-9]{32}(fast|slow|exit1|signal|timeout)\.service", n)
                    for n in names), "unexpected synthetic names")


def check_host_identity(hostname, actual, env):
    # GitHub assigns ephemeral runner names without a stable naming contract.
    # Name equality and a safe label exclude known persistent Lab/Test hosts;
    # containment relies on the explicitly bound, hosted GitHub job and VM checks.
    expected = {"GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
                "RUNNER_OS": "Linux", "GITHUB_REPOSITORY": "fbnk/homelab-sentinel",
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_REF": "refs/heads/review/systemd255-refproof-execution-v3",
                "ImageOS": "ubuntu24", "ImageVersion": "20261129.29.1"}
    require(all(env.get(k)==v for k,v in expected.items()),
            "unexpected hosted workflow or image identity")
    require(actual == hostname and re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", actual)
            and not actual.lower().startswith(("lab", "test")),
            "unexpected or explicitly prohibited hosted runner hostname")


def guard(hostname):
    require(sys.flags.isolated and os.geteuid() == 0 and os.getegid() == 0,
            "root isolated interpreter required")
    check_host_identity(hostname, socket.gethostname(), os.environ)
    release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    require(release.get("ID","").strip('"') == "ubuntu"
            and release.get("VERSION_ID","").strip('"') == "24.04", "not Ubuntu 24.04")
    require(Path("/proc/1/comm").read_text().strip() == "systemd", "PID1 is not systemd")
    version = ctl("--version").stdout.splitlines()[0]
    require(re.match(r"^systemd 255(?:\s|$)", version), "not systemd 255")
    hypervisor = command("/usr/bin/systemd-detect-virt", "--vm").stdout.strip()
    require(hypervisor == "microsoft", "not expected disposable VM")
    for p in (Path("/"), Path("/run"), Path("/run/systemd"), UNIT_DIR):
        s = p.lstat()
        require(stat.S_ISDIR(s.st_mode) and s.st_uid == s.st_gid == 0
                and s.st_mode & 0o022 == 0, "unsafe synthetic unit destination")
    print("HOST-PREREQUISITES PASS", version, hypervisor, flush=True)


def unit_data(root, mode):
    require(mode in MODES and re.fullmatch(r"/run/"+PREFIX+r"[a-f0-9]{32}",str(root)),
            "invalid synthetic payload path")
    path = root / (mode+".sock")
    return ("[Unit]\nDescription=Disposable RefUnit exit control\n"
            "[Service]\nType=oneshot\nRemainAfterExit=no\n"
            "TimeoutStartSec=10s\nTimeoutStopSec=3s\n"
            "CollectMode=inactive-or-failed\n"
            "NoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=yes\nPrivateTmp=yes\n"
            "ExecStart=/usr/bin/python3 -I "+str(root/"payload.py")+" "+str(path)+" "+mode+"\n").encode()


def create(path, data, mode):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
    with os.fdopen(fd,"wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(),mode)
        s = os.fstat(stream.fileno())
        require(s.st_uid == s.st_gid == 0 and s.st_nlink == 1 and stat.S_ISREG(s.st_mode),
                "unsafe created file")
    return s.st_dev,s.st_ino


def verify_file(path, data, mode, identity):
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_uid == s.st_gid == 0
            and s.st_nlink == 1 and stat.S_IMODE(s.st_mode) == mode
            and (s.st_dev,s.st_ino) == identity and s.st_size == len(data),
            "changed synthetic file metadata")
    fd = os.open(path,os.O_NOFOLLOW|os.O_RDONLY)
    with os.fdopen(fd,"rb") as stream:
        st = os.fstat(stream.fileno())
        require((st.st_dev,st.st_ino) == identity and stream.read(len(data)+1) == data,
                "changed synthetic file bytes")


def inventory(names, expected_files):
    validate_names(names)
    roots = shlex.split(ctl("show","--property=UnitPath","--value").stdout)
    require(roots and str(UNIT_DIR) in roots
            and all(Path(x).is_absolute() for x in roots), "unexpected UnitPath")
    for root in map(Path,roots):
        require(not os.path.lexists(root/"service.d"), "generic service drop-in exists")
        for name in names:
            p = root/name
            if p not in expected_files:
                require(not os.path.lexists(p), "synthetic unit collision")
            require(not os.path.lexists(root/(name+".d")), "unexpected drop-in")
            for pattern in ("*.wants","*.requires","*.upholds"):
                for entry in root.glob(pattern):
                    require(not os.path.lexists(entry/name), "unexpected enablement link")


def loaded(unit):
    fields = get_fields(unit, ("Id","Names","FragmentPath","DropInPaths","NeedDaemonReload",
                               "LoadState","ActiveState","SubState","MainPID","Type","RemainAfterExit"))
    require(fields["Id"] == unit and fields["Names"].split() == [unit]
            and fields["FragmentPath"] == str(UNIT_DIR/unit) and fields["DropInPaths"] == ""
            and fields["NeedDaemonReload"] == "no" and fields["LoadState"] == "loaded"
            and fields["Type"] == "oneshot" and fields["RemainAfterExit"] == "no",
            "unexpected effective synthetic unit")
    return fields


def report(listener, unit):
    conn,_ = listener.accept()
    try:
        conn.settimeout(5)
        peer, uid, gid = struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        data = bytearray()
        while not data.endswith(b"\n") and len(data) < 256:
            part = conn.recv(1)
            require(part,"early report close")
            data.extend(part)
        require(data.endswith(b"\n"),"oversized report")
        value = json.loads(data)
        require(set(value) == {"pid","invocation"} and type(value["pid"]) is int
                and value["pid"] == peer and uid == gid == 0
                and isinstance(value["invocation"],str)
                and re.fullmatch("[a-f0-9]{32}",value["invocation"])
                and value["invocation"] != "0"*32,"invalid report identity")
        identity = get_fields(unit,("Id","MainPID","InvocationID","ActiveState"))
        require(identity == {"Id":unit,"MainPID":str(peer),"InvocationID":value["invocation"],
                             "ActiveState":"activating"},"report not current main process")
        return conn,peer,value["invocation"]
    except BaseException:
        conn.close()
        raise


def begin(unit,listener):
    fields = loaded(unit)
    require(fields["ActiveState"] == "inactive" and fields["MainPID"] == "0","unit already active")
    ctl("start","--no-block",unit)
    return report(listener,unit)


def reject(call,reason):
    try:
        call()
    except SafetyError as exc:
        require(str(exc) == reason,"unexpected failure class: "+str(exc))
    else:
        raise SafetyError("negative proof incorrectly passed")


def wait_terminal(unit):
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        fields = loaded(unit)
        if fields["ActiveState"] in ("inactive","failed") and fields["MainPID"] == "0":
            return
        time.sleep(0.1)
    raise SafetyError("synthetic unit not terminal")


def assert_removed(unit):
    # systemd 255 renders the no-job (0, object-path) tuple as an empty Job=.
    fields = get_fields(unit, ("Id", "LoadState", "ActiveState", "SubState", "MainPID",
                               "Refs", "DropInPaths", "Job", "FragmentPath"), absent=True)
    require(fields == {"Id": unit, "LoadState": "not-found", "ActiveState": "inactive",
                       "SubState": "dead", "MainPID": "0", "Refs": "",
                       "DropInPaths": "", "Job": "", "FragmentPath": ""},
            "synthetic unit still loaded, referenced, active or queued")


def verify_release(observer,unit,old):
    fields = get_fields(unit,("Id","Refs"))
    require(fields["Id"] == unit and observer.sender in fields["Refs"].split()
            and old not in fields["Refs"].split(),"sender ref not released")


def exercise(source,hostname):
    guard(hostname)
    unique = secrets.token_hex(16)
    root = Path("/run")/(PREFIX+unique)
    names = {m:PREFIX+unique+m+".service" for m in MODES}
    validate_names(list(names.values()))
    ns, diagnostics = source_definitions(source, frozenset(names.values()))
    class Refs(ns["UnitReferences"]):
        allowed = frozenset(names.values())
    wait = ns["wait_inactive_success"]
    # Manager authentication is checked before any file write.
    with Refs():
        pass
    inventory(list(names.values()),{})
    require(not os.path.lexists(root),"unexpected synthetic directory")
    root.mkdir(mode=0o700)
    directory = root.lstat()
    require(stat.S_IMODE(directory.st_mode)==0o700 and directory.st_uid==directory.st_gid==0,
            "unsafe synthetic directory")
    files, listeners, sockets = {}, {}, {}
    clean = False
    try:
        payload = PAYLOAD.encode()
        path = root/"payload.py"
        files[path] = payload,0o600,create(path,payload,0o600)
        for mode,unit in names.items():
            path = UNIT_DIR/unit
            payload = unit_data(root,mode)
            files[path] = payload,0o644,create(path,payload,0o644)
            path = root/(mode+".sock")
            sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            listeners[mode] = sock
            sock.bind(str(path))
            st = path.lstat()
            sockets[path] = st.st_dev,st.st_ino
            sock.listen(1)
            sock.settimeout(5)
        inventory(list(names.values()),files)
        for path,(data,mode,identity) in files.items():
            verify_file(path,data,mode,identity)
        ctl("daemon-reload",timeout=10)
        # Exact two simultaneous references BEFORE either start.
        with Refs() as refs:
            refs.hold(names["fast"],names["slow"])
            a,ap,ai = begin(names["fast"],listeners["fast"])
            with a:
                b,bp,bi = begin(names["slow"],listeners["slow"])
                with b:
                    require(ai != bi,"foreign duplicate invocation")
                    a.sendall(b"A"); b.sendall(b"A")
                    wait(refs,names["fast"],ap,ai,timeout=5)
                    time.sleep(0.35)  # real post-exit retention window, longer than 72ms original
                    wait(refs,names["fast"],ap,ai,timeout=5)
                    wait(refs,names["slow"],bp,bi,timeout=5)
            print("PASS fast+slow two refs and retained post-exit evidence",flush=True)
            a,ap2,ai2 = begin(names["fast"],listeners["fast"])
            with a:
                require(ai2 != ai,"second invocation not fresh")
                a.sendall(b"A")
                wait(refs,names["fast"],ap2,ai2,timeout=5)
                reject(lambda:wait(refs,names["fast"],ap2,ai,timeout=1),
                       "Completion snapshot has wrong unit, sender or invocation")
                reject(lambda:wait(refs,names["fast"],ap2+1,ai2,timeout=1),
                       "Unit invocation did not exit normally with success")
            print("PASS fresh invocation / wrong invocation / wrong PID",flush=True)
        for mode in ("exit1","signal","timeout"):
            unit = names[mode]
            with Refs() as refs:
                refs.hold(unit)
                conn,pid,inv = begin(unit,listeners[mode])
                with conn:
                    conn.sendall(b"A")
                    if mode == "timeout":
                        # Check actual live state and bounded rejection. A last
                        # systemctl call can itself reach the remaining deadline.
                        require(get_fields(unit,("MainPID","InvocationID","ActiveState")) ==
                                {"MainPID":str(pid),"InvocationID":inv,"ActiveState":"activating"},
                                "timeout control not live")
                        t0=time.monotonic()
                        try:
                            reject(lambda:wait(refs,unit,pid,inv,timeout=0.3),
                                   "Unit did not become inactive within the bounded wait")
                        except subprocess.TimeoutExpired:
                            pass
                        require(time.monotonic()-t0 < 1.5,"timeout control exceeded bound")
                        wait(refs,unit,pid,inv,timeout=5)
                    else:
                        wait_terminal(unit)
                        fields = get_fields(unit,("InvocationID","ExecMainPID","Result","ExecMainCode",
                                                  "ExecMainStatus","ActiveState","SubState"))
                        expected = ("exit-code","1","1") if mode=="exit1" else ("signal","2","15")
                        require(fields["InvocationID"]==inv and fields["ExecMainPID"]==str(pid)
                                and tuple(fields[k] for k in ("Result","ExecMainCode","ExecMainStatus"))==expected,
                                "negative real exit not observed")
                        reject(lambda:wait(refs,unit,pid,inv,timeout=1),
                               "Probe failed or its MainPID changed")
            print("PASS negative "+mode,flush=True)
        # A separate observer retains the object so lost ref is tested against
        # actual nonzero completed metadata, not defaults after possible GC.
        unit = names["fast"]
        with Refs() as observer:
            observer.hold(unit)
            try:
                with Refs() as refs:
                    refs.hold(unit)
                    conn,pid,inv = begin(unit,listeners["fast"])
                    with conn:
                        conn.sendall(b"A")
                        wait(refs,unit,pid,inv,timeout=5)
                    old = refs.sender
                    refs.bus.close()  # actual disconnect: daemon releases sender references
                    deadline=time.monotonic()+3
                    while old in get_fields(unit,("Refs",))["Refs"].split() and time.monotonic()<deadline:
                        time.sleep(0.05)
                    verify_release(observer,unit,old)
                    reject(lambda:wait(refs,unit,pid,inv,timeout=1),
                           "Completion snapshot has wrong unit, sender or invocation")
            except SafetyError as exc:
                require(str(exc)=="Could not release the private systemd unit references",
                        "unexpected lost-connection cleanup error")
            else:
                raise SafetyError("lost connection cleanup unexpectedly passed")
        print("PASS real reference loss / disconnect / cleanup HOLD",flush=True)
        # Deliberately inject second RefUnit failure in the test-local subclass;
        # first acquisition and its release are real D-Bus operations.
        class Partial(Refs):
            def manager(self,method,unit):
                if method=="RefUnit" and unit==names["slow"]:
                    raise SafetyError("injected second RefUnit failure")
                return super().manager(method,unit)
        with Refs() as observer:
            observer.hold(names["fast"])
            partial = Partial()
            try:
                with partial:
                    old = partial.sender
                    partial.hold(names["fast"],names["slow"])
            except SafetyError as exc:
                require(str(exc)=="injected second RefUnit failure","partial failure changed")
            else:
                raise SafetyError("partial failure not triggered")
            verify_release(observer,names["fast"],old)
        print("PASS partial acquisition compensation (injected second failure, real release)",flush=True)
        clean = True
    finally:
        for sock in listeners.values():
            sock.close()
        # On an unexpected failure, preserve all owned artifacts/evidence and
        # let the synthetic units' 10s start bounds terminate them. Do not stop,
        # reset failed units, recursively remove, or otherwise mutate state.
        if not clean:
            print("HOLD: inspect synthetic inventory "+str(root),flush=True)
    # All checks first, then exact identity-authorized nonrecursive cleanup.
    inventory(list(names.values()),files)
    for unit in names.values():
        wait_terminal(unit)
    st=root.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0
            and stat.S_IMODE(st.st_mode)==0o700 and (st.st_dev,st.st_ino)==(directory.st_dev,directory.st_ino),
            "synthetic directory changed")
    require({x.name for x in root.iterdir()} ==
            {p.name for p in files if p.parent==root}|{p.name for p in sockets},
            "unexpected synthetic directory contents")
    for path,(data,mode,identity) in files.items():
        verify_file(path,data,mode,identity)
    for path,identity in sockets.items():
        st = path.lstat()
        require(stat.S_ISSOCK(st.st_mode) and st.st_uid==st.st_gid==0
                and (st.st_dev,st.st_ino)==identity,"socket changed")
    for path in files:
        path.unlink()
    for path in sockets:
        path.unlink()
    root.rmdir()
    ctl("daemon-reload",timeout=10)
    inventory(list(names.values()),{})
    require(not os.path.lexists(root),"synthetic root retained unexpectedly")
    for unit in names.values():
        assert_removed(unit)
    print("PASS verified manager cleanup: five synthetic units not-found, no refs or jobs", flush=True)
    print("NATIVE REFUNIT CONTROL PASS (synthetic units only; no Sentinel acceptance)",flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--offline-check",action="store_true")
    parser.add_argument("--native-github-hosted-ubuntu-24.04",dest="native",action="store_true")
    parser.add_argument("--hostname")
    args=parser.parse_args()
    require(args.offline_check != args.native,
            "choose exactly one mode")
    if args.offline_check:
        ns,_=source_definitions(args.source,frozenset())
        require(len(ns["_EXIT_FIELDS"])==13,"wrong completion fields")
        print("OFFLINE AST PIN PASS (no native operations)")
    else:
        require(args.hostname,"explicit hosted-runner hostname required")
        exercise(args.source,args.hostname)

if __name__=="__main__":
    try:
        main()
    except (SafetyError,OSError,ValueError,subprocess.SubprocessError) as exc:
        # Only locally constructed labels, no raw subprocess stdout/stderr.
        print("HOLD: "+(str(exc) if isinstance(exc,SafetyError) else type(exc).__name__),
              file=sys.stderr)
        raise SystemExit(2)
