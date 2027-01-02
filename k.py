#!/usr/bin/env python3
"""One machine of the farm (copied to the public repo frame-batch as k.py; standard library only). It knows nothing about the work: the private pack on Drive
says what to install and what to run. Only "ok" or "fail" reaches the public log; reasons and timings travel through the private folder.
Machines PULL: each takes the next task nobody has, so a fast one does more, a late one still helps and a slow one is raced at the end (the same share took 4 to 17 minutes on
different GitHub machines, 2 Jan 2027).
The pack is laid out under the same absolute paths as on the sender's machine, so the engine runs here unchanged and results go back to the same paths."""
import json, os, shutil, subprocess, sys, tarfile, threading, time, traceback, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

W = Path(os.environ.get("VA_W", "/tmp/va")); API = "https://www.googleapis.com/drive/v3/files"; K, HF = Path.home() / "k", Path.home() / "hf"; PY = K / "venv/bin/python"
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

    def ls(s, parent, fields="id,name,createdTime"):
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


class Board:
    """Who does what, kept as empty files in the private folder: c.<task>.<machine> claimed, r.<task> result, f.<task>.<machine> failed. First claim wins."""
    def __init__(s, drive, V, me): s.d, s.V, s.me, s.fd, s.lock, s.pace, s.mine, s.idle = drive, V["viec"], me, V["fd"], threading.Lock(), 1.0, set(), 0; s.order = sorted(range(len(s.V)), key=lambda k: -s.V[k].get("nang", 1)); s.blank = W / "blank"; s.blank.write_text("-")

    def look(s):
        L = s.d.ls(s.fd); C, F = {}, {}
        for n, f in L.items():
            p = n.split(".")
            if p[0] in "cf" and len(p) == 3: (C if p[0] == "c" else F).setdefault(int(p[1]), {})[p[2]] = (f["createdTime"], f["id"])
        return {int(n[2:]) for n in L if n[:2] == "r."}, C, F, "viec.json" in L

    def next(s):
        """A task nobody has; then one whose machine has failed or been slower than this one would be; None when there is nothing left to help with."""
        from datetime import datetime, timezone
        with s.lock:
            end = time.time() + 60
            while True:
                try: done, C, F, alive = s.look()
                except OSError: return None
                left = [k for k in s.order if k not in done and k not in s.mine and len(F.get(k, {})) < 2]
                if not alive or not left: return None
                live = lambda k: {m: v for m, v in C.get(k, {}).items() if m not in F.get(k, {})}
                free = [k for k in left if not live(k)]; now = datetime.now(timezone.utc)
                if free: k = free[(s.me * 7 + len(s.mine)) % min(len(free), 12)] if len(free) > 3 else free[0]
                else:
                    age = lambda k: (now - datetime.fromisoformat(min(live(k).values())[0].replace("Z", "+00:00"))).total_seconds()
                    slow = [k for k in left if len(live(k)) == 1 and age(k) > s.V[k].get("nang", 1) * s.pace * .9 + 20]; k = max(slow, key=age) if slow else None
                if k is None:
                    if time.time() > end: return None                   # enough waiting: give the machine back to other jobs
                    time.sleep(5); continue
                s.d.put(s.blank, f"c.{k}.{s.me}", s.fd)
                if free:
                    c = {m: v for m, v in s.look()[1].get(k, {}).items() if m not in F.get(k, {})}
                    if c and min(c, key=c.get) != str(s.me): s.mine.add(k); continue          # somebody was a moment earlier
                s.mine.add(k); return k


def main():
    P = json.loads(os.environ["PLAN"]); i = int(os.environ["I"]); drive = Drive(take=True); w = W; w.mkdir(); T = [("start", time.time())]; step = lambda s: T.append((s, time.time())); say = dict(viec=0, cpu=next((l.split(":")[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "?")); fd = P["o"]
    def spent(): return {a: round(c - b, 1) for (a, b), (_, c) in zip(T[1:], T[2:] + [("", time.time())])}
    def note(name, text): f = w / name; f.write_text(text); drive.put(f, name, fd)
    try:
        try:
            step("fetch"); H = drive.ls(fd)
            if "viec.json" not in H: print("ok"); return 0               # nobody is waiting any more
            drive.get(H["viec.json"]["id"], w / "viec.json"); V = json.loads((w / "viec.json").read_text()); V["fd"] = fd; home = Path(V["home"]); own(V["goc"], V["home"]); note(f"s.{i}", "-")
            if V.get("chung"):
                drive.get(H[V["chung"]]["id"], w / "c.tgz")
                with tarfile.open(w / "c.tgz") as t: t.extractall(os.environ.get("VA_GIAI", "/"), filter=lambda m, p: m)          # our own pack: absolute paths without the first slash
            new = install(V["may"], home, step)
            if os.environ.get("GITHUB_OUTPUT"): Path(os.environ["GITHUB_OUTPUT"]).open("a").write(f"moi={int(new and i == P['i'][0])}\n")
            step("work"); B = Board(drive, V, i); locks, guard = {}, threading.Lock(); N = V["may"].get("tien_trinh", 1); env = {**os.environ, **V.get("env", {}), "HOME": str(home), "HF_HOME": str(HF), "HF_HUB_OFFLINE": "1", "TQDM_DISABLE": "1", "PYTHONUNBUFFERED": "1", "PATH": f"{K}/venv/bin:" + os.environ["PATH"]}
            def bring(name, paths):
                with guard: l = locks.setdefault(name, threading.Lock())
                with l:
                    miss = [q for q in paths if not Path(q).exists()]
                    if miss:
                        f = w / name; drive.get(H[name]["id"], f)
                        for q in miss: Path(q).parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(f, q + ".part"); os.replace(q + ".part", q)
                        f.unlink()
            def hand(k, v, secs):
                out = w / f"r.{k}"; n = 0
                with tarfile.open(out, "w:gz", compresslevel=1) as t:
                    for x in map(Path, v["ra"]):
                        for q in ([x] if x.is_file() else sorted(p for p in x.rglob("*") if p.is_file() and not p.is_symlink()) if x.is_dir() else []): t.add(q, str(q)[1:]); n += 1
                if not n: raise RuntimeError("no result")
                drive.put(out, f"r.{k}", fd); out.unlink()
            def worker(ex):
                q = None; sent = []; tail = []
                def ask(v):
                    nonlocal q
                    if q is None or q.poll() is not None: q = subprocess.Popen([str(PY), *V["lenh"]], cwd=V["goc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True, errors="replace")
                    q.stdin.write(json.dumps(v, ensure_ascii=False) + "\n"); q.stdin.flush(); tail.clear()
                    for line in q.stdout:
                        if line.startswith("\x1e"): return None if line[1:].strip() == "ok" else "".join(tail)[-2500:]
                        tail.append(line); del tail[:-60]
                    q.wait(); return f"process ended ({q.returncode}) " + "".join(tail)[-2500:]
                while (k := B.next()) is not None:
                    v = V["viec"][k]; t0 = time.time()
                    try:
                        need = {}; [need.setdefault(name, []).append(p) for p, name in v["tep"].items()]; [bring(*x) for x in need.items()]; [Path(x).parent.mkdir(parents=True, exist_ok=True) for x in v["ra"]]; t1 = time.time(); bad = ask(v)
                        if bad is not None: raise RuntimeError(bad)
                        d = time.time() - t1; B.pace = .5 * B.pace + .5 * d / max(.1, v.get("nang", 1)); say["viec"] += 1; say.setdefault("do", []).append([k, round(t1 - t0, 1), round(d, 1)]); sent.append(ex.submit(hand, k, v, d))
                    except Exception as e: note(f"f.{k}.{i}", f"{type(e).__name__}: {e}"[-3000:])
                if q and q.poll() is None: q.stdin.close(); q.wait(timeout=60)
                for s in sent: s.result()
            with ThreadPoolExecutor(3) as ex, ThreadPoolExecutor(N) as ws: [f.result() for f in [ws.submit(worker, ex) for _ in range(N)]]
            step("end"); say.update(giay=spent(), luu=not new); note(f"x.{i}.{P['n']}", json.dumps(say, ensure_ascii=False)); print("ok"); return 0
        except Exception as e: say.update(loi=f"{T[-1][0]} / {type(e).__name__} / {e}"[-2500:], giay=spent()); note(f"x.{i}.{P['n']}", json.dumps(say, ensure_ascii=False)); raise
    except BaseException: print("fail"); return 0                       # the sender already knows; a red run would only mail an alarm


if __name__ == "__main__": sys.exit(main())
