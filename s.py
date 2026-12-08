#!/usr/bin/env python3
"""One shorts slice: fetch the packs, set up, render, return the result. Quiet by design (details of a failure go to the private marker)."""
import json, os, shutil, subprocess, sys, tarfile, time, urllib.error, urllib.parse, urllib.request

J = json.load(open('shorts.json')); I = int(sys.argv[1]); W = '/tmp/w'; C = os.path.expanduser('~/.cache/autoshorts')
STAGE = ['start']; T = {}; LOG = []
_T = {'t': '', 'e': 0}


def tok():
    if time.time() > _T['e'] - 120:
        v = {k: os.environ.get('GDRIVE_' + k, '').strip().split('=', 1)[-1].strip().strip('"') for k in ('CLIENT_ID', 'CLIENT_SECRET', 'REFRESH_TOKEN')}
        b = urllib.parse.urlencode({'client_id': v['CLIENT_ID'], 'client_secret': v['CLIENT_SECRET'], 'refresh_token': v['REFRESH_TOKEN'], 'grant_type': 'refresh_token'}).encode()
        try: d = json.load(urllib.request.urlopen('https://oauth2.googleapis.com/token', b, timeout=60))
        except urllib.error.HTTPError as e: raise RuntimeError(f'login {e.code}')
        _T.update(t=d['access_token'], e=time.time() + int(d.get('expires_in', 3600)))
    return {'Authorization': 'Bearer ' + _T['t']}


def req(url, data=None, h=None, m=None, tries=6):
    for k in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, data, {**tok(), **(h or {})}, method=m), timeout=600)
        except RuntimeError: raise
        except urllib.error.HTTPError as e:
            if k == tries - 1 or e.code in (400, 401, 403, 404): raise RuntimeError(f'drive {e.code}')
            time.sleep(2 ** k)
        except Exception:
            if k == tries - 1: raise
            time.sleep(2 ** k)


def fetch(fid, dst):
    r = req(f'https://www.googleapis.com/drive/v3/files/{fid}?alt=media&supportsAllDrives=true')
    with open(dst, 'wb') as w:
        for c in iter(lambda: r.read(1 << 22), b''): w.write(c)


def send(path, name, parent):
    meta = json.dumps({'name': name, 'parents': [parent]}).encode(); n = os.path.getsize(path)
    loc = req('https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&supportsAllDrives=true', meta,
              {'Content-Type': 'application/json; charset=UTF-8', 'X-Upload-Content-Length': str(n)}, 'POST').headers['Location']
    req(loc, open(path, 'rb').read(), {'Content-Length': str(n)}, 'PUT')


def mark(kind, text=''):
    p = f'/tmp/{I}.{kind}'; open(p, 'w').write(text)
    try: send(p, f'{I}.{kind}', J['o'])
    except Exception: pass


def alive():
    """False once the caller deleted the batch folder (it moved on): the slice stops instead of burning a runner."""
    try: return not json.load(req(f"https://www.googleapis.com/drive/v3/files/{J['o']}?fields=trashed&supportsAllDrives=true", tries=2)).get('trashed')
    except RuntimeError as e: return 'drive 404' not in str(e)
    except Exception: return True


def sh(cmd, cwd=None, env=None, tries=1):
    for k in range(tries):
        with open('/tmp/sh.log', 'wb') as lf: p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=lf, stderr=subprocess.STDOUT)
        n = 0
        while p.poll() is None:
            time.sleep(5); n += 1
            if n % 12 == 0 and not alive(): p.kill(); raise SystemExit(0)
        if p.returncode == 0: return
        time.sleep(5)
    LOG.append(open('/tmp/sh.log', 'rb').read().decode('utf-8', 'replace')[-3000:])
    raise RuntimeError(f'exit {p.returncode}')


def merge(src, dst):
    for d, _, fs in os.walk(src):
        o = os.path.join(dst, os.path.relpath(d, src)); os.makedirs(o, exist_ok=True)
        for f in fs: shutil.move(os.path.join(d, f), os.path.join(o, f))


def main():
    t0 = time.time(); os.makedirs(W, exist_ok=True); STAGE[0] = 'login'; mark('start')
    STAGE[0] = 'fetch'
    for k, fid in (('c', J['c']), ('e', J['e'][str(I)])):
        fetch(fid, f'/tmp/{k}.tgz'); tarfile.open(f'/tmp/{k}.tgz').extractall(W, filter='tar'); os.remove(f'/tmp/{k}.tgz')
    if os.path.isdir(f'{W}/cache'): merge(f'{W}/cache', C); shutil.rmtree(f'{W}/cache')
    M, E = json.load(open(f'{W}/meta.json')), json.load(open(f'{W}/m.json'))
    STAGE[0] = 'deps'; T['fetch'] = time.time() - t0
    fv = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True).stdout.split()[2:3]
    if M.get('ffmpeg') and fv and fv[0].split('-')[0] != M['ffmpeg']: raise RuntimeError('ffmpeg differs')   # the picture would differ
    pip = [sys.executable, '-m', 'pip', 'install', '-q', '--disable-pip-version-check']
    want = M['pip'] + (M['torch'] if E.get('torch') else [])
    idx = ['--extra-index-url', 'https://download.pytorch.org/whl/cpu'] if E.get('torch') else []
    try: sh(pip + idx + want)
    except RuntimeError:   # an exact pin not on the index: same packages, newest versions
        LOG.clear(); sh(pip + idx + [p.split('==')[0] for p in want], tries=2)
    pw = os.path.expanduser('~/pw'); os.makedirs(pw, exist_ok=True)
    sh(['npm', 'install', '-s', '--no-audit', '--no-fund', '--prefix', pw, f'playwright@{M["pw"]}'], tries=2)
    sh([f'{pw}/node_modules/.bin/playwright', 'install', '--with-deps', 'chromium', 'chromium-headless-shell'], tries=2)
    env = dict(os.environ, NODE_PATH=f'{pw}/node_modules', PYTHONUNBUFFERED='1')
    T['setup'] = time.time() - t0 - T['fetch']
    STAGE[0] = 'render'; t1 = time.time(); A = f'{W}/root/tools/autoshorts'; O = '/tmp/o'; os.makedirs(O, exist_ok=True)
    sh([sys.executable, 'render.py', f'{W}/e.json', f'work/{E["id"]}', O], cwd=A, env=env)
    out = f'{O}/{E["id"]}.mp4'
    if not os.path.exists(out): raise RuntimeError('no output')
    T['render'] = time.time() - t1
    STAGE[0] = 'send'; wk = f'{A}/work/{E["id"]}'; json.dump(T, open(f'{O}/t.json', 'w'))
    with tarfile.open(f'/tmp/{I}.tgz', 'w:gz') as t:   # the small artefacts the caller's checks read (scene, subject, timings…)
        for f in sorted(os.listdir(wk)):
            if f.endswith(('.json', '.ass', '.txt')) and os.path.getsize(f'{wk}/{f}') < 20 << 20: t.add(f'{wk}/{f}', arcname='work/' + f)
        for f in (f'{E["id"]}.json', f'{E["id"]}.jpg', 't.json'):
            if os.path.exists(f'{O}/{f}'): t.add(f'{O}/{f}', arcname='out/' + f)
    send(f'/tmp/{I}.tgz', f'{I}.tgz', J['o']); send(out, f'{I}.mp4', J['o'])


# a failed slice is REPORTED (the `.fail` marker, with its details, in the private folder) and the job still ends green: the caller
# renders that slice itself. A batch whose pack is gone (the caller already moved on) simply ends.
try: main(); print('ok', {k: round(v) for k, v in T.items()})
except SystemExit: print('batch withdrawn')
except BaseException as e:
    if STAGE[0] == 'fetch' and 'drive 404' in str(e): print('batch withdrawn')
    else:
        print('fail', STAGE[0])
        mark('fail', f'{STAGE[0]} {type(e).__name__}: {str(e)[-300:]}\n' + '\n'.join(LOG)[-4000:])
