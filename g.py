#!/usr/bin/env python3
"""One private part of a voice job on a farm machine (copied to frame-batch as g.py). Only a fixed status reaches the Actions log."""
import json, os, subprocess, sys, tarfile, tempfile
from pathlib import Path

from c import Drive, run

CPU = "https://download.pytorch.org/whl/cpu"


def main():
    try:
        plan = json.loads(Path("giong.json").read_text()); i = int(sys.argv[1]); drive = Drive(plan["o"])
        with tempfile.TemporaryDirectory() as tmp:
            w = Path(tmp); stage = "fetch"
            try:
                drive.fetch(plan["c"], w / "p.tgz")
                with tarfile.open(w / "p.tgz") as t: t.extractall(w, filter="data")
                stage = "setup"; pip = lambda *a: run(sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", *a)
                pip("torch==2.9.1", "torchaudio==2.9.1", "--index-url", CPU); pip("voxcpm==2.0.3", "soundfile", "--extra-index-url", CPU)
                run(sys.executable, "-c", "from huggingface_hub import snapshot_download as s; s('openbmb/VoxCPM2', revision='7936080b41163874f38610f46f438e2c0757f9fd')")
                stage = "read"; v, parts = json.loads((w / "viec.json").read_text().replace("@/", f"{w}/")); (w / "ra").mkdir(); f = w / "t.json"; f.write_text(json.dumps([v, parts[i]]))
                p = subprocess.run([sys.executable, str(w / "doc.py"), str(f)], capture_output=True, text=True, env=dict(os.environ, TQDM_DISABLE="1", VA_LUONG=str(os.cpu_count())))
                out = w / "r.tgz"; got = sorted((w / "ra").glob("*.wav"))
                if p.returncode and not got: raise RuntimeError(p.stderr[-1500:])
                with tarfile.open(out, "w:gz", compresslevel=1) as t: [t.add(q, q.name) for q in got]
                stage = "upload"; drive.send(out, f"{i}.tgz"); print("ok"); return 0
            except Exception as e: m = w / "mark"; m.write_text(f"{stage} / {type(e).__name__} / {e}"[:1800]); drive.send(m, f"{i}.fail"); raise
    except BaseException: print("fail"); return 1


if __name__ == "__main__": sys.exit(main())
