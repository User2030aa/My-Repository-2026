"""Optional Render runtime for an approved separate OpenAI Secure MCP Tunnel.

Default off. No secrets in command-line arguments. Only a pinned official archive
can be fetched. Public web service remains available if the optional tunnel fails.
"""
import hashlib
import io
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import signal
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
import urllib.request
import urllib.error
import zipfile

VERSION = "v0.0.23"
# Official SHA256SUMS.txt (manifest SHA256:
# 067f738e45f773e454f91640feb905409df5c53752037ca0d1b22637e4b1a97e).
RELEASE_HASHES = {
    "x86_64": ("amd64", "efec9415c4a565f569d93cb535782428bf53d0ec9566afbb80a352e8525c192f"),
    "aarch64": ("arm64", "eb2613d8d6dbcfdb6ed1babf9e7cedb031a4294e9ebddeead74b59621a06787a"),
}
MAX_ARCHIVE = 120 * 1024 * 1024
LOCK = threading.Lock()
STATUS = "disabled"
PROC = None
STOP = threading.Event()
WORKER = None
# Fixed, bounded restart budget. Never retry provider requests or refresh credentials.
RECONNECT_DELAYS = (5,15,45)
# A process can remain alive with a broken tunnel. Bounded readiness recovery.
STARTUP_GRACE = 120
MAX_UNHEALTHY_AFTER_READY = 6

def official_url(url):
    u = urlsplit(url)
    if u.scheme != "https" or u.username or u.password or u.port or u.query or u.fragment:
        return False
    arch = {"x86_64":"amd64", "aarch64":"arm64"}.get(platform.machine())
    if not arch:
        return False
    name = f"tunnel-client-{VERSION}-linux-{arch}.zip"
    return ((u.hostname == "github.com" and u.path == f"/openai/tunnel-client/releases/download/{VERSION}/{name}")
            or (u.hostname == "persistent.oaistatic.com" and u.path.startswith("/tunnel-client/") and f"/{VERSION}/" in u.path and u.path.endswith("/"+name)))

def configuration(env=None):
    env = os.environ if env is None else env
    if env.get("CLOUD_TUNNEL_ENABLED") != "approved":
        return None
    if env.get("CLOUD_PRIVATE_LOOPBACK") != "enabled":
        raise ValueError("Private loopback is not enabled")
    tunnel_id = env.get("CLOUD_CONTROL_PLANE_TUNNEL_ID", "")
    key = env.get("CLOUD_CONTROL_PLANE_API_KEY", "")
    release = RELEASE_HASHES.get(platform.machine())
    if not release:
        raise ValueError("Unsupported Linux architecture")
    arch, expected = release
    default_url = f"https://github.com/openai/tunnel-client/releases/download/{VERSION}/tunnel-client-{VERSION}-linux-{arch}.zip"
    url = env.get("CLOUD_TUNNEL_ARCHIVE_URL", default_url)
    sha = env.get("CLOUD_TUNNEL_ARCHIVE_SHA256", expected).lower()
    if not re.fullmatch(r"tunnel_(?:[a-z0-9]{4}_)?[a-z0-9]{32}", tunnel_id) or not key:
        raise ValueError("Separate tunnel and runtime key required")
    if tunnel_id == env.get("CONTROL_PLANE_TUNNEL_ID"):
        raise ValueError("Do not reuse another tunnel")
    if not official_url(url) or not secrets.compare_digest(sha, expected):
        raise ValueError("Official pinned release archive and SHA256 required")
    return tunnel_id, key, url, sha

def set_status(status):
    global STATUS
    with LOCK:
        STATUS = status

def status():
    with LOCK:
        return STATUS

def unpack_binary(raw, expected_sha, directory):
    if len(raw)>MAX_ARCHIVE or not secrets.compare_digest(hashlib.sha256(raw).hexdigest(), expected_sha):
        raise ValueError("Archive verification failed")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        candidates = [m for m in z.infolist() if PurePosixPath(m.filename).name == "tunnel-client" and not m.is_dir()]
        if len(candidates)!=1 or candidates[0].file_size>MAX_ARCHIVE:
            raise ValueError("Missing or ambiguous binary")
        # Extract only an exact filename to a controlled directory, never archive paths.
        target=directory/"tunnel-client"
        with z.open(candidates[0]) as src, target.open("xb") as dst:
            while data:=src.read(1024*1024):
                dst.write(data)
        target.chmod(0o700)
        return target

def child_env(tunnel_id, key):
    env={k:os.environ[k] for k in ("PATH","HOME","LANG","LC_ALL","SSL_CERT_FILE","SSL_CERT_DIR","HTTPS_PROXY","HTTP_PROXY","NO_PROXY") if k in os.environ}
    env.update(CONTROL_PLANE_TUNNEL_ID=tunnel_id,CONTROL_PLANE_API_KEY=key,MCP_SERVER_URL="http://127.0.0.1:18765/mcp",HEALTH_LISTEN_ADDR="127.0.0.1:18766")
    return env

def _terminate(proc):
    if proc.poll() is None:
        try:proc.terminate()
        except ProcessLookupError:pass
    try:proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:proc.kill()
        except ProcessLookupError:pass
        proc.wait(timeout=5)

def _run_child(binary,tunnel_id,key):
    """Supervise one verified tunnel child; no provider dispatch here."""
    global PROC
    if STOP.is_set():return
    # No secrets or raw transport logs leave the child process.
    proc=subprocess.Popen([str(binary),"run","--log.level=info","--log.format=json","--health.listen-addr=127.0.0.1:18766"],env=child_env(tunnel_id,key),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    with LOCK:PROC=proc
    try:
        set_status("starting")
        started=time.monotonic();ever_ready=False;unhealthy=0
        while not STOP.is_set() and proc.poll() is None and not STOP.wait(5):
            if proc.poll() is not None:break
            try:
                with urllib.request.urlopen("http://127.0.0.1:18766/readyz",timeout=2) as response:
                    ready=response.status==200
            except urllib.error.HTTPError as exc:
                ready=False
                # Expose only a fixed category, never upstream messages or credentials.
                body=exc.read(512).decode("utf-8","replace").lower()
                if "oauth discovery pending" in body: category="oauth_discovery_pending"
                elif "oauth discovery failed" in body: category="oauth_discovery_failed"
                elif "mcp probe failed" in body: category="mcp_probe_failed"
                else: category="readiness_pending"
                exc.close()
            except Exception:
                ready=False
                category="health_unreachable"
            else:
                category="readiness_pending"
            set_status("ready" if ready else category)
            if ready:
                ever_ready=True;unhealthy=0
            else:
                unhealthy+=1
                if ((ever_ready and unhealthy>=MAX_UNHEALTHY_AFTER_READY) or
                    (not ever_ready and time.monotonic()-started>=STARTUP_GRACE)):
                    set_status("unhealthy_restart_pending");break
    finally:
        try:_terminate(proc)
        finally:
            with LOCK:PROC=None

def _supervise(binary,tunnel_id,key):
    for attempt in range(len(RECONNECT_DELAYS)+1):
        if STOP.is_set():
            set_status("stopped");return
        _run_child(binary,tunnel_id,key)
        if STOP.is_set():
            set_status("stopped");return
        if attempt==len(RECONNECT_DELAYS):
            set_status("retry_exhausted");return
        set_status("reconnecting")
        if STOP.wait(RECONNECT_DELAYS[attempt]):
            set_status("stopped");return

def worker(cfg):
    tunnel_id,key,url,sha=cfg
    try:
        set_status("verifying_release")
        with urllib.request.urlopen(url,timeout=30) as response:
            raw=response.read(MAX_ARCHIVE+1)
        with tempfile.TemporaryDirectory(prefix="ask-claude-tunnel-") as d:
            binary=unpack_binary(raw,sha,Path(d))
            del raw
            _supervise(binary,tunnel_id,key)
    except Exception:
        set_status("stopped" if STOP.is_set() else "blocked")

def start():
    global WORKER
    try:
        cfg=configuration()
    except (ValueError,OSError):
        set_status("configuration_required");return
    if cfg is None: return
    with LOCK:
        if STOP.is_set() or WORKER is not None:return
        WORKER=threading.Thread(target=worker,args=(cfg,),daemon=True,name="cloud-tunnel-supervisor")
        WORKER.start()

def stop():
    STOP.set()
    with LOCK:
        proc=PROC
    if proc is not None and proc.poll() is None:
        try:proc.terminate()
        except ProcessLookupError:pass

