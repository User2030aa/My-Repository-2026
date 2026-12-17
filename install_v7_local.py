"""User-level installation of the standalone synthetic V7 local runtime."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from v8_core import LOCAL_VERSION as VERSION
FILES = (
    "v7_local.py", "v7_local_claude.py", "v7_local_files.py", "v7_mcp_adapter.py", "v7_file_engine.py", "v7_transfer.py",
    "v7_verification.py", "v7_exchange.py", "v7_resume_store.py", "v8_core.py", "cloud_files.py", "cloud_media.py",
    "Start-V7-Local.ps1", "Start-AskClaude7.cmd", "V7_LOCAL_SETUP.md",
    "Start-AskClaude8.cmd", "Start-V8-Local.ps1", "Register-AskClaude8-Startup.ps1", "V8_RELEASE.md",
    "prepare_media_assets.py", "requirements-media.txt", "requirements-files.txt",
)

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def runtime_env():
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
    return {key: os.environ[key] for key in allowed if key in os.environ}

def check_files(source, target):
    return all((target/name).is_file() and not (target/name).is_symlink()
               and digest(source/name)==digest(target/name) for name in FILES)

def self_test(target):
    subprocess.run([sys.executable, "-B", str(target/"v7_local.py"), "--self-test"],
                   cwd=target, env=runtime_env(), check=True, timeout=30)

def install(source, target):
    source, target = Path(source).resolve(), Path(target).absolute()
    if not all((source/name).is_file() and not (source/name).is_symlink() for name in FILES):
        raise ValueError("Incomplete or unsafe package")
    manifest=source/"SHA256SUMS.txt"
    if manifest.is_file():
        expected=dict((line.split("  ",1)[1],line.split("  ",1)[0])
                      for line in manifest.read_text(encoding="utf-8").splitlines() if "  " in line)
        if any(expected.get(name)!=digest(source/name) for name in FILES):
            raise ValueError("Package checksum mismatch")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("Unsafe installation directory")
    if target.exists():
        if target.is_symlink() or not target.is_dir() or not check_files(source,target):
            raise ValueError("Existing version differs; choose another installation directory")
        self_test(target)
        return target
    stage = Path(tempfile.mkdtemp(prefix=".ask-claude7-",dir=target.parent))
    try:
        for name in FILES:
            shutil.copyfile(source/name,stage/name)
        if not check_files(source,stage):raise ValueError("Copy verification failed")
        self_test(stage)
        # On Windows rename fails if target exists; we never overwrite it.
        if target.exists():raise ValueError("Installation target already exists")
        stage.rename(target)
        return target
    finally:
        if stage.exists():shutil.rmtree(stage)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--install-dir",type=Path)
    p.add_argument("--start",action="store_true")
    p.add_argument("--port",type=int,default=18765)
    args=p.parse_args()
    if not 1<=args.port<=65535:p.error("invalid port")
    if sys.version_info[:2]!=(3,12):p.error("Python 3.12 is required")
    if args.install_dir is None:
        local=os.environ.get("LOCALAPPDATA")
        if sys.platform!="win32" or not local:p.error("Use --install-dir outside Windows")
        args.install_dir=Path(local)/"AskClaude8"/VERSION
    target=install(Path(__file__).resolve().parent,args.install_dir)
    print("Verified installation:",target,flush=True)
    if args.start:
        return subprocess.run([sys.executable,"-B",str(target/"v7_local.py"),"--port",str(args.port)],
                              cwd=target,env=runtime_env(),check=False).returncode
    return 0

if __name__=="__main__":
    raise SystemExit(main())

