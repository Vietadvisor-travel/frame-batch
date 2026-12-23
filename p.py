#!/usr/bin/env python3
"""One slice: fetch the pack, run what it holds, hand the result back. Quiet by design (details go to the private folder)."""
import json, os, subprocess, sys, tarfile, time, urllib.error, urllib.parse, urllib.request

J = json.load(open('pix.json')); I = int(sys.argv[1]); R = J.get('r', 1); W = '/tmp/w'; T0 = time.time(); _T = {'t': '', 'e': 0}
API = 'https://www.googleapis.com/drive/v3/files'


def tok():
    if time.time() > _T['e'] - 120:
        v = {k: os.environ.get('GDRIVE_' + k, '').strip().split('=', 1)[-1].strip().strip('"') for k in ('CLIENT_ID', 'CLIENT_SECRET', 'REFRESH_TOKEN')}
        b = urllib.parse.urlencode({'client_id': v['CLIENT_ID'], 'client_secret': v['CLIENT_SECRET'], 'refresh_token': v['REFRESH_TOKEN'], 'grant_type': 'refresh_token'}).encode()
        for k in range(4):
            try: d = json.load(urllib.request.urlopen('https://oauth2.googleapis.com/token', b, timeout=60)); break
            except urllib.error.HTTPError as e: raise RuntimeError(f'login {e.code}')
            except OSError:
                if k == 3: raise
                time.sleep(2 ** k)
        _T.update(t=d['access_token'], e=time.time() + int(d.get('expires_in', 3600)))
    return {'Authorization': 'Bearer ' + _T['t']}


def req(url, data=None, h=None, m=None, tries=6):
    for k in range(tries):
        try: return urllib.request.urlopen(urllib.request.Request(url, data, {**tok(), **(h or {})}, method=m), timeout=600)
        except RuntimeError: raise
        except urllib.error.HTTPError as e:
            if k == tries - 1 or e.code in (400, 401, 404): raise RuntimeError(f'drive {e.code}')
        except Exception:
            if k == tries - 1: raise
        time.sleep(2 ** k)


def fetch(fid, dst):
    r = req(f'{API}/{fid}?alt=media&supportsAllDrives=true')
    with open(dst, 'wb') as w:
        for c in iter(lambda: r.read(1 << 22), b''): w.write(c)


def send(path, name):
    n = os.path.getsize(path)
    loc = req(API.replace('/drive/', '/upload/drive/') + '?uploadType=resumable&supportsAllDrives=true', json.dumps({'name': name, 'parents': [J['o']]}).encode(),
              {'Content-Type': 'application/json; charset=UTF-8', 'X-Upload-Content-Length': str(n)}, 'POST').headers['Location']
    req(loc, open(path, 'rb').read(), {'Content-Length': str(n)}, 'PUT')


def mark(kind, text=''):
    p = f'/tmp/m.{kind}'; open(p, 'w').write(text)
    try: send(p, f'{R}.{I}.{kind}')
    except Exception: pass


def alive():
    """False once the caller removed the folder (it moved on): the slice stops."""
    try: return not json.load(req(f"{API}/{J['o']}?fields=trashed&supportsAllDrives=true", tries=2)).get('trashed')
    except RuntimeError as e: return 'drive 404' not in str(e)
    except Exception: return True


def taken():
    """Already back, or a later round is on it (the caller stopped and went on): nothing to do here."""
    q = urllib.parse.urlencode({'q': f"'{J['o']}' in parents and trashed = false", 'fields': 'files(name)', 'pageSize': 1000, 'supportsAllDrives': 'true', 'includeItemsFromAllDrives': 'true'})
    x = [f['name'].split('.') for f in json.load(req(f'{API}?{q}'))['files']]
    return any(n[1:] == [str(I), 'tar'] or (n[1:] == [str(I), 'start'] and int(n[0]) > R) for n in x if len(n) == 3)


def sh(cmd, **k):
    """Run quietly; the output goes to the returned text, a non-zero exit raises with its tail."""
    with open('/tmp/sh.log', 'w+b') as lf:
        p = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT, start_new_session=True, **k); at = time.time()
        while p.poll() is None:
            time.sleep(0.5)
            if time.time() - at > 60:
                at = time.time()
                if not alive(): os.killpg(p.pid, 9); raise SystemExit(0)
        lf.seek(0); s = lf.read().decode('utf-8', 'replace')
    if p.returncode: raise RuntimeError(f'exit {p.returncode}\n{s[-6000:]}')
    return s


# a failed slice is REPORTED in the private folder and the job still ends green: the caller decides what to do with it
try:
    if taken(): raise SystemExit(0)
    fetch(J['c'], '/tmp/c.tgz'); tarfile.open('/tmp/c.tgz').extractall(W, filter='tar'); mark('start')
    sys.path.insert(0, W); import job
    out = job.main(I, sys.modules['__main__']); send(out, f'{R}.{I}.tar'); print('ok', round(time.time() - T0))
except SystemExit: print('withdrawn')
except BaseException as e:
    if 'drive 404' in str(e): print('withdrawn')
    else: print('fail'); mark('fail', f'{type(e).__name__}: {str(e)[-6000:]}')
