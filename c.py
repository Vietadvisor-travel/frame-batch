#!/usr/bin/env python3
"""One private render. Only a fixed status reaches the Actions log."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.parse
import urllib.request

API = "https://www.googleapis.com/drive/v3/files"
MODELS = {
    "kokoro-v1.0.int8.onnx": "ae315a79b623f244700e4afb9246c46a26066782e049ba174bf3ba433970ee9c",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


class Drive:
    def __init__(self, folder):
        self.folder = folder
        # Never pass OAuth secrets to npm, pip, Chromium or the engine.
        auth = {}
        for key in ("client_id", "client_secret", "refresh_token"):
            name = "GDRIVE_" + key.upper()
            auth[key] = os.environ.pop(name).strip().removeprefix(name + "=").strip('"')
        self.body = urllib.parse.urlencode(dict(auth, grant_type="refresh_token")).encode()
        self.expires = 0

    def request(self, url, data=None, method=None, **headers):
        for n in range(4):
            try:
                if time.monotonic() >= self.expires:
                    with urllib.request.urlopen("https://oauth2.googleapis.com/token", self.body, timeout=60) as r:
                        token = json.load(r)
                    self.expires = time.monotonic() + int(token.get("expires_in", 3600)) - 120
                    self.auth = "Bearer " + token["access_token"]
                if hasattr(data, "seek"):
                    data.seek(0)
                req = urllib.request.Request(url, data, dict(headers, Authorization=self.auth), method=method)
                return urllib.request.urlopen(req, timeout=600)
            except OSError:
                if n == 3:
                    raise
                time.sleep(2 ** n)

    def fetch(self, fid, path):
        with self.request(f"{API}/{fid}?alt=media&supportsAllDrives=true") as r, path.open("wb") as f:
            shutil.copyfileobj(r, f, 1 << 22)

    def send(self, path, name):
        meta = json.dumps({"name": name, "parents": [self.folder]}).encode()
        size = str(path.stat().st_size)
        url = API.replace("/drive/", "/upload/drive/") + "?uploadType=resumable&supportsAllDrives=true"
        with self.request(url, meta, "POST", **{"Content-Type": "application/json",
                                                "X-Upload-Content-Length": size}) as response:
            location = response.headers["Location"]
        with path.open("rb") as f, self.request(location, f, "PUT", **{"Content-Length": size}):
            pass


def run(*cmd, cwd=None, **env):
    subprocess.run(cmd, cwd=cwd, env={**os.environ, **env}, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, check=True)


def setup(work, reel, edl):
    run("sudo", "apt-get", "update", "-qq")
    run("sudo", "apt-get", "install", "-y", "-qq", "ffmpeg", "fonts-noto-color-emoji",
        "fonts-dejavu-core", "fonts-liberation2", "libsndfile1")
    packages = ["opencv-python-headless==4.11.0.86", "numpy", "Pillow", "fonttools", "scipy", "soundfile"]
    matte = any(f["kind"] == "behind_subject" for b in edl["beats"] for f in b.get("fx", []))
    if matte or edl.get("voice"):
        packages.append("onnxruntime")
    if edl.get("voice"):
        packages += ["kokoro-onnx==0.4.9", "faster-whisper==1.2.1", "av==19.0.2"]
    run(sys.executable, "-m", "pip", "install", "--disable-pip-version-check", *packages)
    cache = Path.home() / ".cache/vietadvisor-video"
    cache.mkdir(parents=True, exist_ok=True)
    if edl.get("voice"):
        release = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1"
        for name, checksum in MODELS.items():
            path = cache / name
            run("curl", "-fsSL", "--retry", "3", "-o", path, f"{release}/{name}")
            with path.open("rb") as model:
                if hashlib.file_digest(model, "sha256").hexdigest() != checksum:
                    raise ValueError("model checksum")
    if matte:
        model = "rvm_mobilenetv3_fp32.onnx"
        run("curl", "-fsSL", "--retry", "3", "-o", cache / model,
            f"https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/{model}")
    run("npm", "ci", "--no-audit", "--no-fund", cwd=reel)
    pw = (work / "pw").read_text()
    if not re.fullmatch(r"\d+\.\d+\.\d+", pw):
        raise ValueError("browser version")
    browsers = work / "browsers"
    run("npx", "--yes", f"playwright@{pw}", "install", "--with-deps", "--only-shell", "chromium",
        cwd=work, PLAYWRIGHT_BROWSERS_PATH=str(browsers))
    return next(p for p in browsers.rglob("*") if p.name in ("chrome-headless-shell", "headless_shell")
                and p.is_file() and os.access(p, os.X_OK))


def render(plan, i, drive, work):
    marker = work / "marker"
    stage = "start"
    try:
        marker.write_text("1")
        drive.send(marker, f"{i}.start")
        stage = "fetch"
        for fid in (plan["c"], plan["e"][str(i)]):
            pack = work / "pack.tgz"
            drive.fetch(fid, pack)
            with tarfile.open(pack, "r:gz") as tar:
                tar.extractall(work, filter="data")
            pack.unlink()
        reel = work / "tools/video/reel"
        job = work / "job"
        stage = "setup"
        browser = setup(work, reel, json.loads((job / "edl.json").read_text()))
        stage = "render"
        run("node", reel / "render.mjs", job, cwd=reel,
            REEL_PYTHON=sys.executable, REEL_CHROMIUM=str(browser))
        stage = "upload"
        result = work / "result.tgz"
        with tarfile.open(result, "w:gz", compresslevel=1) as tar:
            for p in (job / "out").iterdir():
                if p.is_file() and not p.is_symlink():
                    tar.add(p, p.name)
        drive.send(result, f"{i}.tgz")
        return True
    except Exception as e:
        # Details travel only through the private folder.
        reason = f"{stage} / {type(e).__name__}"
        if isinstance(e, subprocess.CalledProcessError):
            reason += f" / {Path(e.cmd[0]).name} (exit {e.returncode})"
        marker.write_text(reason)
        drive.send(marker, f"{i}.fail")
        return False


def main():
    try:
        plan = json.loads(Path("reels.json").read_text())
        i = int(sys.argv[1])
        if i not in plan["todo"]:
            raise ValueError()
        with tempfile.TemporaryDirectory() as tmp:
            ok = render(plan, i, Drive(plan["o"]), Path(tmp))
    except BaseException:
        ok = False
    print("ok" if ok else "fail")
    return int(not ok)


if __name__ == "__main__":
    sys.exit(main())
