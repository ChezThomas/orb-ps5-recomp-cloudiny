"""Private offline WSL2 worker for Windows; no personal distro selection."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from builder.build_cancel import CANCELLED, BuildCancelled
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from builder import PROJECT_ROOT

RESULT = "ORBITALS_RESULT "
PROGRESS = "ORBITALS_PROGRESS "
DISTRO = os.environ.get("PS5_UNIVERSAL_WSL_DISTRO", "").strip() or "OrbitalsBuilder-v2"
USER = os.environ.get("PS5_UNIVERSAL_WSL_USER", "").strip() or "orbitals"
MARKER = os.environ.get("PS5_UNIVERSAL_WSL_MARKER", "").strip() or "orbitals-builder-image-v2"
MARKER_PATH = os.environ.get("PS5_UNIVERSAL_WSL_MARKER_PATH", "").strip() or "/etc/orbitals-builder-image"
BOOTSTRAP_MARKER = "orbitals-builder-bootstrap-v2"
ROOTFS = "wsl-rootfs.tar"
UBUNTU_WSL_BASE = "https://cdimages.ubuntu.com/ubuntu-wsl/noble/daily-live/current/"
UBUNTU_WSL_FILE = "noble-wsl-amd64.wsl"


def decode_wsl(raw):
    """WSL diagnostics can be UTF-16LE; Linux worker protocol is UTF-8."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace").replace("\x00", "").strip()
    if raw and raw.count(b"\x00") > len(raw) / 5:
        odd = raw[1::2].count(0)
        even = raw[::2].count(0)
        return raw.decode("utf-16-le" if odd >= even else "utf-16-be", errors="replace").replace("\x00", "").strip()
    return raw.decode("utf-8", errors="replace").strip()


def _wsl(*args, timeout=120):
    try:
        return subprocess.run(["wsl.exe", *map(str, args)], capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as exc:
        raise RuntimeError("WSL2 is not installed. Enable WSL2 in Windows (administrator approval and reboot may be required), then reopen the Builder.") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("WSL did not respond. Check Windows virtualization and WSL service health; no personal distributions were removed.") from exc


def _checked(*args, timeout=120):
    p = _wsl(*args, timeout=timeout)
    if p.returncode:
        raise RuntimeError("WSL operation failed: " + decode_wsl(p.stdout) + "\n" + decode_wsl(p.stderr))
    return decode_wsl(p.stdout)


def _storage():
    return Path(os.environ.get("ORBITALS_WSL_HOME") or (Path(os.environ["LOCALAPPDATA"]) / "OrbitalsBuilder" / "WSL"))


@contextmanager
def _setup_lock(root):
    import msvcrt
    root.mkdir(parents=True, exist_ok=True)
    with (root / "setup.lock").open("a+b") as f:
        f.seek(0, 2)
        if f.tell() == 0:
            f.write(b"0"); f.flush()
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Another Builder instance is initializing WSL. Try again after it completes.") from exc
        try:
            yield
        finally:
            f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


def _sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _download_ubuntu_wsl_image(cache_dir, progress=None):
    """Download and SHA-256-verify the official Ubuntu 24.04 WSL base image."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    if progress:
        progress(1, "[WSL2] Fetching official Ubuntu 24.04 WSL checksums...")
    try:
        with urllib.request.urlopen(UBUNTU_WSL_BASE + "SHA256SUMS", timeout=60) as resp:
            sums = resp.read().decode("ascii")
    except OSError as exc:
        raise RuntimeError(
            "Unable to download Ubuntu 24.04 WSL image metadata. "
            "Check your internet connection or use the full offline Windows ZIP."
        ) from exc
    expected = None
    for line in sums.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[1].lstrip("*") == UBUNTU_WSL_FILE:
            expected = fields[0].lower()
            break
    if not expected or not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise RuntimeError("Cannot find official Ubuntu 24.04 WSL SHA-256 digest.")
    dest = cache_dir / "noble-wsl-amd64.tar.gz"
    if dest.is_file() and _sha256(dest) == expected:
        return dest
    temp = dest.with_suffix(dest.suffix + ".partial")
    if progress:
        progress(1, "[WSL2] Downloading official Ubuntu 24.04 WSL base image (first launch only)...")
    try:
        with urllib.request.urlopen(UBUNTU_WSL_BASE + UBUNTU_WSL_FILE, timeout=300) as resp, temp.open("wb") as out:
            shutil.copyfileobj(resp, out, 1024 * 1024)
    except OSError as exc:
        temp.unlink(missing_ok=True)
        raise RuntimeError(
            "Unable to download Ubuntu 24.04 WSL base image. "
            "Check your internet connection and retry."
        ) from exc
    if _sha256(temp) != expected:
        temp.unlink(missing_ok=True)
        raise RuntimeError("Ubuntu 24.04 WSL image checksum mismatch; refusing to import.")
    temp.replace(dest)
    return dest


def _provision_online_distro(progress=None):
    """Install required Linux build tools inside the newly imported private WSL2 distro."""
    from scripts.prepare_private_wsl_image import FACTORY_SETUP

    if progress:
        progress(2, "[WSL2] Installing Linux build tools & Vulkan headers inside private distro (first launch only, takes a few minutes)...")
    cmd = ["wsl.exe", "-d", DISTRO, "-u", "root", "--cd", "/", "--exec", "/bin/bash", "-s"]
    tail = deque(maxlen=32)
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    with proc:
        try:
            proc.stdin.write(FACTORY_SETUP.encode("utf-8"))
            proc.stdin.close()
        except BrokenPipeError:
            pass
        for raw in proc.stdout:
            if raw.strip():
                tail.append(raw)
                msg = decode_wsl(raw)
                if msg and progress:
                    progress(2, f"[WSL2 setup] {msg}")
        rc = proc.wait()
    if rc:
        raise RuntimeError(
            f"Private WSL2 environment setup failed (exit {rc}). "
            "Check internet connectivity inside WSL2 and click Verify Kit to retry.\n"
            + decode_wsl(b"".join(tail))
        )


def _read_distro_file(path):
    p = _wsl("-d", DISTRO, "-u", "root", "--cd", "/", "--exec", "/bin/cat", path, timeout=30)
    if p.returncode:
        return None
    return decode_wsl(p.stdout).strip()


def ensure_private_distro(progress=None):
    root = _storage()
    with _setup_lock(root):
        listing = _wsl("--list", "--quiet")
        names = {line.strip().lstrip("\ufeff").casefold() for line in decode_wsl(listing.stdout).splitlines()}
        needs_online_provision = False
        if DISTRO.casefold() not in names:
            image = PROJECT_ROOT / ROOTFS
            checksum = PROJECT_ROOT / (ROOTFS + ".sha256")
            dest = root / DISTRO
            if dest.exists() and any(dest.iterdir()):
                raise RuntimeError(f"Private WSL install directory is not empty: {dest}. No files were removed. Inspect it before retrying.")
            if image.is_file() and checksum.is_file():
                expected = checksum.read_text(encoding="ascii").split()[0].lower()
                if progress: progress(1, "[WSL2] Checking bundled Linux filesystem...")
                if _sha256(image) != expected:
                    raise RuntimeError("Bundled Linux filesystem checksum mismatch. Extract a fresh release ZIP.")
                dest.mkdir(parents=True, exist_ok=True)
                if progress: progress(2, "[WSL2] Importing private Linux environment (first launch only)...")
                _checked("--import", DISTRO, dest, image, "--version", "2", timeout=1800)
            else:
                if progress: progress(1, "[WSL2] No offline rootfs bundled; auto-provisioning private Ubuntu 24.04 WSL2 distro...")
                base_image = _download_ubuntu_wsl_image(root / "_cache", progress=progress)
                dest.mkdir(parents=True, exist_ok=True)
                if progress: progress(2, "[WSL2] Importing private Ubuntu 24.04 base distro (first launch only)...")
                _checked("--import", DISTRO, dest, base_image, "--version", "2", timeout=1800)
                _checked("-d", DISTRO, "-u", "root", "--cd", "/", "--exec", "/bin/sh", "-c",
                         f"printf '%s\\n' '{BOOTSTRAP_MARKER}' > /etc/orbitals-builder-bootstrap")
                needs_online_provision = True
        else:
            existing_marker = _read_distro_file(MARKER_PATH)
            if existing_marker != MARKER:
                boot_marker = _read_distro_file("/etc/orbitals-builder-bootstrap")
                if boot_marker == BOOTSTRAP_MARKER:
                    if progress: progress(2, "[WSL2] Resuming interrupted private Linux environment setup...")
                    needs_online_provision = True
                else:
                    raise RuntimeError(f"Existing {DISTRO} does not match the Builder's image. It was not modified or removed.")
        if needs_online_provision:
            _provision_online_distro(progress=progress)
        marker = _checked("-d", DISTRO, "-u", USER, "--cd", "/", "--exec", "/bin/cat", MARKER_PATH)
        if marker != MARKER:
            raise RuntimeError(f"Existing {DISTRO} does not match the Builder's image. It was not modified or removed.")
        if progress: progress(3, "[WSL2] Private Linux environment ready.")
    return DISTRO


def _live_progress(line, pct):
    """Display child output; estimate overall progress only within known stages."""
    match = re.search(r"\[detail\] (\d+)/(\d+) NUP extraction & verification:", line)
    if match and 5 <= pct < 15:
        done, total = map(int, match.groups())
        if total > 0:
            pct = max(pct, min(14, 8 + int(6 * done / total)))
    match = re.search(r"C generated:\s*(\d+)/(\d+) chunks", line)
    if match and 15 <= pct < 26:
        done, total = map(int, match.groups())
        if total > 0:
            pct = max(pct, min(25, 16 + int(9 * done / total)))
    match = re.search(r"\[cc\]\s+(\d+)/(\d+)", line)
    if match and 15 <= pct < 45:
        done, total = map(int, match.groups())
        if total > 0:
            pct = max(pct, min(44, 26 + int(18 * done / total)))
    if line.startswith("{"):
        try:
            event = json.loads(line)
            if isinstance(event, dict) and event.get("phase") in ("translate", "done"):
                total = int(event.get("discovered", 0))
                translated = int(event.get("translated", 0))
                cached = int(event.get("cached", 0))
                failed = int(event.get("failed", 0))
                if total > 0 and 72 <= pct < 88:
                    processed = max(0, min(total, translated + cached + failed))
                    pct = max(pct, min(87, 72 + int(15 * processed / total)))
                    line = (f"[shaders] {processed:,}/{total:,} processed | "
                            f"{translated:,} translated | {cached:,} cached | {failed:,} failed")
                    if event.get("phase") == "done":
                        line += f" | {event.get('validated', '?')} validated; {event.get('invalid', '?')} invalid"
        except (ValueError, TypeError, OverflowError):
            pass
    return pct, line


def _invoke(action, options, progress=None, cancel_file=None):
    distro = ensure_private_distro(progress)
    command = ["wsl.exe", "--distribution", distro, "--user", USER,
               "--cd", str(PROJECT_ROOT), "--exec", "/usr/bin/python3",
               "-u", "-m", "builder.wsl_entry", action]
    payload = json.dumps({k: str(v.absolute()) if isinstance(v, Path) else v for k, v in options.items()})
    if cancel_file is not None:
        command[-2:] = ["builder.wsl_supervisor"]
        payload = json.dumps({"options": json.loads(payload), "cancel_file": str(cancel_file)})
    tail = deque(maxlen=32)
    cancelled = None
    result = None
    pct = 3
    try:
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as exc:
        raise RuntimeError(f"Unable to start private WSL worker: {exc}") from exc
    with proc:
        try:
            proc.stdin.write((payload + "\n").encode("utf-8"))
            proc.stdin.close()
        except BrokenPipeError:
            pass
        for raw in proc.stdout:
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line.startswith(RESULT):
                result = json.loads(line[len(RESULT):])
            elif line.startswith(CANCELLED):
                cancelled = json.loads(line[len(CANCELLED):])
            elif line.startswith(PROGRESS):
                next_pct, message = json.loads(line[len(PROGRESS):])
                pct = max(pct, int(next_pct))
                if action == "build":
                    pct, message = _live_progress(message, pct)
                if progress:
                    progress(pct, message)
            elif raw.strip():
                tail.append(raw)
                message = decode_wsl(raw)
                if message:
                    pct, message = _live_progress(message, pct)
                    if progress:
                        progress(pct, message)
        rc = proc.wait()
        if rc == 0 and cancelled is not None:
            raise BuildCancelled(cancelled)
        if rc or result is None:
            raise RuntimeError(f"WSL build backend failed (exit {rc}).\n" + decode_wsl(b"".join(tail)))
    return result


def collect_readiness(title_dir, shader_cache_dir, *, sdk_dir=None, progress_cb=None):
    report = _invoke("check", dict(title_dir=title_dir, shader_cache_dir=shader_cache_dir, sdk_dir=sdk_dir), progress_cb)
    report["pyqt6"] = {"ok": True, "path": "Windows GUI"}
    return report


def run_full_build(*, progress_cb=None, cancel_request=None, **options):
    if cancel_request is None:
        return Path(_invoke("build", options, progress_cb))
    if cancel_request.requested():
        raise BuildCancelled("Cancelled before compilation began.")
    with tempfile.TemporaryDirectory(prefix="orbitals-cancel-") as temp:
        signal_path = Path(temp) / "cancel"
        cancel_request.bind(signal_path)
        try:
            return Path(_invoke("build", options, progress_cb, cancel_file=signal_path))
        finally:
            cancel_request.unbind()


def generate_artwork(title_dir, cover_image, logo_image=None, *, progress_cb=None):
    return Path(_invoke("artwork", dict(title_dir=title_dir, cover_image=cover_image,
                                      logo_image=logo_image), progress_cb))
