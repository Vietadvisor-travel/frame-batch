#!/usr/bin/env python3
"""One machine of the farm (copied to the public repo frame-batch as k.py; standard library only). It knows nothing about the work: the private pack on Drive
says what to install and what to run. Only "ok" or "fail" reaches the public log; reasons and timings travel through the private folder.
The pack is laid out under the same absolute paths as on the sender's machine, so the engine runs here unchanged and results go back to the same paths."""
import json, os, shutil, subprocess, sys, tarfile, threading, time, traceback, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

API = "https://www.googleapis.com/drive/v3/files"; K, HF = Path.home() / "k", Path.home() / "hf"
# K: the cached part (Python, packages, small public models), never anything of ours. HF: big models, straight from Hugging Face every time: 5 GB in 35 s, while unpacking them from the cache hung for minutes (measured 2 Jan 2027).


class Drive:
    """Small Drive client, shared with the sender (gui.py). Takes the keys out of the environment when asked, so nothing started later can read them."""
    def __init__(s, take=False):
        get = os.environ.pop if take else os.environ.get
        s.body = urllib.parse.urlencode({"grant_type": "refresh_token", **{k.lower(): (get("GDRIVE_" + k, "") or "").strip().split("=", 1)[-1].strip().strip('"') for k in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN")}}).encode(); s.end, s.auth, s.lock = 0, "", threading.Lock()

    def token(s):
        with s.lock:
            if time.time() > s.end:
                with urllib.request.urlopen("https://oauth2.googleapis.com/token", s.body, timeout=60) as r: j = json.load(r)
                s.auth, s.end = "Bearer " + j["access_token"], time.time() + int(j.get("expires_in", 3600)) - 180
            return s.auth

    def req(s, url, data=None, method=None, tries=6, **h):
        for n in range(tries):
            try:
                if hasattr(data, "seek"): data.seek(0)
                return urllib.request.urlopen(urllib.request.Request(url, data, {**h, "Authorization": s.token()}, method=method), timeout=600)
            except OSError as e:
                if n == tries - 1 or isinstance(e, urllib.error.HTTPError) and e.code in (400, 404): raise
                time.sleep(min(20, 2 ** n))

    def get(s, fid, path):
        for n in range(4):                                              # a download cut in the middle is taken again from the start
            try:
                with s.req(f"{API}/{fid}?alt=media") as r, open(path, "wb") as f: shutil.copyfileobj(r, f, 1 << 22); want = r.headers.get("Content-Length")
                if not want or os.path.getsize(path) == int(want): return
            except OSError:
                if n == 3: raise
        raise OSError("incomplete download")

    def put(s, path, name, parent):
        n = str(os.path.getsize(path)); up = API.replace("/drive/", "/upload/drive/") + "?uploadType=resumable&fields=id"
        for k in range(4):
            try:
                with s.req(up, json.dumps(dict(name=name, parents=[parent])).encode(), "POST", **{"Content-Type": "application/json", "X-Upload-Content-Length": n}) as r: to = r.headers["Location"]
                with open(path, "rb") as f, s.req(to, f, "PUT", tries=1, **{"Content-Length": n}) as r: return json.load(r)["id"]
            except OSError:
                if k == 3: raise
                time.sleep(2 ** k)

    def ls(s, parent, fields="id,name"):
        out, page = {}, ""
        while page is not None:
            with s.req(API + "?" + urllib.parse.urlencode(dict(q=f"'{parent}' in parents and trashed=false", fields=f"nextPageToken,files({fields})", pageSize=1000, **({"pageToken": page} if page else {})))) as r: j = json.load(r)
            [out.setdefault(f["name"], f) for f in j["files"]]; page = j.get("nextPageToken")
        return out

    def folder(s, name, parent):
        f = s.ls(parent).get(name) if parent else None
        if f: return f["id"]
        with s.req(API + "?fields=id", json.dumps(dict(name=name, mimeType="application/vnd.google-apps.folder", parents=[parent])).encode(), "POST", **{"Content-Type": "application/json"}) as r: return json.load(r)["id"]

    def rm(s, fid): s.req(f"{API}/{fid}", method="DELETE").close()


def sh(*a, ok=False, **env):
    r = subprocess.run([str(x) for x in a], env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if r.returncode and not ok: raise RuntimeError(f"{Path(str(a[0])).name} {a[1] if len(a) > 1 else ''} ({r.returncode}): " + r.stdout.decode("utf-8", "replace")[-1500:])
    return r.returncode


def install(m, home, step=lambda s: None):
    """Everything the kind of work needs, kept in ~/k so that the next machine only unpacks it. True = it was built here and is worth saving."""
    new = not (K / "done").exists(); py = K / "venv/bin/python"; env = dict(UV_PYTHON_INSTALL_DIR=str(K / "py"), UV_CACHE_DIR="/tmp/uv", HF_HOME=str(HF), UV_LINK_MODE="copy")
    if new:
        shutil.rmtree(K, ignore_errors=True); K.mkdir(); sh("python3", "-m", "venv", "/tmp/u"); sh("/tmp/u/bin/pip", "install", "-q", "uv"); uv = "/tmp/u/bin/uv"
        sh(uv, "venv", "--python", m["python"], "--python-preference", "only-managed", K / "venv", **env)
        step("pip")
        for a in m["pip"]: sh(uv, "pip", "install", "--python", py, *a, **env)
    step("deb")
    if m.get("deb"):
        d = K / "deb"; (Path("/tmp/c")).write_text("man-db man-db/auto-update boolean false\n"); sh("sudo", "debconf-set-selections", "/tmp/c", ok=True); sh("sudo", "rm", "-f", "/var/lib/man-db/auto-update", ok=True)
        if new: (d / "partial").mkdir(parents=True); sh("sudo", "apt-get", "update", "-qq"); sh("sudo", "apt-get", "install", "-y", "-qq", "--download-only", "-o", f"Dir::Cache::archives={d}", *m["deb"]); sh("sudo", "chown", "-R", str(os.getuid()), d); shutil.rmtree(d / "partial", ignore_errors=True); [p.unlink() for p in d.glob("lock")]
        L = sorted(d.glob("*.deb"))
        if L and sh("sudo", "dpkg", "-i", *L, ok=True): sh("sudo", "apt-get", "update", "-qq"); sh("sudo", "apt-get", "install", "-y", "-qq", "-f", *m["deb"])
    step("model")
    for url, size, to in m.get("tep", []):
        f = K / "tep" / to.replace("/", "_")
        if new: f.parent.mkdir(exist_ok=True); sh("curl", "-fsSL", "--retry", "4", "-o", f, url)
        if f.stat().st_size != size: raise RuntimeError(f"model size: {to}")
        t = home / to; t.parent.mkdir(parents=True, exist_ok=True); t.exists() or t.symlink_to(f)
    for repo, rev, only in m.get("hf", []):
        sh(py, "-c", "import sys, json; from pathlib import Path; from huggingface_hub import snapshot_download as s; p = Path(s(sys.argv[1], revision=sys.argv[2], allow_patterns=json.loads(sys.argv[3]))); r = p.parents[1] / 'refs'; r.mkdir(exist_ok=True); (r / 'main').write_text(p.name)", repo, rev, json.dumps(only), **env)
    if new: (K / "done").touch()
    return new


def own(*dirs):
    for d in dirs: sh("sudo", "mkdir", "-p", d); sh("sudo", "chown", str(os.getuid()), d); sh("sudo", "chmod", "a+rx", d); [sh("sudo", "chmod", "a+x", p) for p in Path(d).parents if str(p) != "/"]


def main():
    P = json.loads(os.environ["PLAN"]); i = int(os.environ["I"]); drive = Drive(take=True); w = Path("/tmp/va"); w.mkdir(); T = [("start", time.time())]; step = lambda s: T.append((s, time.time())); say = {}
    try:
        try:
            step("fetch"); H = drive.ls(P["o"]); "viec.json" in H or sys.exit(0)          # nobody is waiting any more
            drive.get(H["viec.json"]["id"], w / "viec.json"); V = json.loads((w / "viec.json").read_text()); home, part = Path(V["home"]), V["phan"][i]; own(V["goc"], V["home"]); done = Path(V["goc"]) / ".farm"; done.mkdir(exist_ok=True)
            (w / "up").write_text(str(i)); drive.put(w / "up", f"{i}.{P['n']}.start", P["o"])
            def lay(x):
                name, paths = x; f = w / name; drive.get(H[name]["id"], f)
                if name.endswith(".tgz"):
                    with tarfile.open(f) as t: t.extractall("/", filter=lambda m, p: m)          # our own pack: absolute paths without the first slash
                else:
                    for q in paths: Path(q).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(f, q)
                f.unlink()
            need = {}
            for k in part:
                for q, name in V["viec"][k]["tep"].items(): need.setdefault(name, []).append(q)
            lay((V["chung"], [])) if V.get("chung") else None
            with ThreadPoolExecutor(6) as ex: list(ex.map(lay, need.items()))
            step("setup"); new = install(V["may"], home, step)
            if os.environ.get("GITHUB_OUTPUT"): Path(os.environ["GITHUB_OUTPUT"]).open("a").write(f"moi={int(new and i == P['i'][0])}\n")
            step("work"); tasks = [V["viec"][k] for k in part]; job = w / "phan.json"; job.write_text(json.dumps(tasks, ensure_ascii=False)); [Path(x).parent.mkdir(parents=True, exist_ok=True) for t in tasks for x in t["ra"]]
            r = subprocess.run([str(K / "venv/bin/python"), *V["lenh"], str(job)], cwd=V["goc"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, **V.get("env", {}), "HOME": str(home), "HF_HOME": str(HF), "HF_HUB_OFFLINE": "1", "TQDM_DISABLE": "1", "PATH": f"{K}/venv/bin:" + os.environ["PATH"]}); text = r.stdout.decode("utf-8", "replace")
            step("upload"); out = w / "r.tgz"; n = 0
            if r.returncode: say["loi"] = text[-2500:]
            say["log"] = text[-1500:]
            with tarfile.open(out, "w:gz", compresslevel=1) as t:
                for k in part:
                    for x in map(Path, V["viec"][k]["ra"]):
                        for q in ([x] if x.is_file() else sorted(p for p in x.rglob("*") if p.is_file() and not p.is_symlink()) if x.is_dir() else []): t.add(q, str(q)[1:]); n += 1
                say["giay"] = {a: round(c - b, 1) for (a, b), (_, c) in zip(T[1:], T[2:] + [("", time.time())])}; say["luu"] = not new; f = w / "so.json"; f.write_text(json.dumps(say, ensure_ascii=False)); t.add(f, "so.json")
            if r.returncode and not n: raise RuntimeError(say["loi"])
            drive.put(out, f"{i}.tgz", P["o"]); print("ok"); return 0
        except Exception as e: f = w / "mark"; f.write_text(f"{T[-1][0]} / {type(e).__name__} / {e}"[-3000:] + "\n" + traceback.format_exc()[-600:]); drive.put(f, f"{i}.{P['n']}.fail", P["o"]); raise
    except BaseException: print("fail"); return 0                       # the sender already knows; a red run would only mail an alarm


if __name__ == "__main__": sys.exit(main())
