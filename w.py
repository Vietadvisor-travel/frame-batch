#!/usr/bin/env python3
"""One private part of a picture job. Only a fixed status reaches the Actions log."""
import json, subprocess, sys, tarfile, tempfile
from pathlib import Path

from c import Drive, run


def main():
    try:
        plan = json.loads(Path("wow.json").read_text()); i = int(sys.argv[1]); drive = Drive(plan["o"])
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp); mark = w / "mark"; stage = "fetch"
            try:
                drive.fetch(plan["c"], w / "p.tgz")
                with tarfile.open(w / "p.tgz") as t: t.extractall(w, filter="data")
                stage = "setup"; run("sudo", "apt-get", "update", "-qq"); run("sudo", "apt-get", "install", "-y", "-qq", "libegl1", "libgl1", "libxi6", "libxxf86vm1", "libxkbcommon0", "libsm6", "libxrender1", "libxfixes3")
                run(sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "bpy==5.1.2", "numpy", "scipy", "opencv-python-headless==4.11.0.86", "Pillow", "fonttools")
                stage = "render"; T = json.loads((w / "tasks.json").read_text())[i]; out = w / "result.tgz"
                with tarfile.open(out, "w:gz", compresslevel=1) as tar:
                    for n, (tool, name, part) in enumerate(T):
                        J = json.loads((w / name).read_text().replace("@/", f"{w}/")); J.update(out=str(w / f"o{n}"), part=part, threads=4); f = w / f"t{n}.json"; f.write_text(json.dumps(J))
                        if tool == "mapfly.py": (w / f"o{n}").mkdir(); [(w / f"o{n}" / p.name).symlink_to(p) for p in (w / J["land"]).iterdir()]
                        p = subprocess.run([sys.executable, str(w / "tools/video/wow" / tool), str(f)], capture_output=True, text=True)
                        if p.returncode: raise RuntimeError(p.stderr[-1500:])
                        for q in sorted((w / f"o{n}").iterdir()):
                            if not q.is_symlink(): tar.add(q, f"{name[:-5]}/{q.name}")
                stage = "upload"; drive.send(out, f"{i}.tgz"); print("ok"); return 0
            except Exception as e: mark.write_text(f"{stage} / {type(e).__name__} / {e}"[:1800]); drive.send(mark, f"{i}.fail"); raise
    except BaseException: print("fail"); return 1


if __name__ == "__main__": sys.exit(main())
