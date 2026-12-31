"""Makes a release: python tools/release.py [--publish notes.md]

Without --publish it builds everything into preview/release and sends nothing. With it:
1. refuses changes that are not committed, or a commit that is not on GitHub,
2. checks that the program, the add-on and the package have one version, and that no name of this computer's user is
   in the program,
3. makes a patch from every program published before. They are kept in %LOCALAPPDATA%/bloodblender-releases, because
   only the published file itself can be a patch's start. Never delete or rebuild one,
4. puts the patches on the branch `patches`, which has no history, and the program, the add-on and the list of patches
   on the release,
5. removes older releases.
Needs Python 3.14 or later for zstd, LLVM and Blood on PATH, and gh.
"""
import compression.zstd as zstd, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, time, zipfile

REPO = 'exodus941/BloodBlender'
HOME = pathlib.Path(__file__).resolve().parents[1]
OUT = HOME / 'preview' / 'release'
KEPT = pathlib.Path(os.environ['LOCALAPPDATA']) / 'bloodblender-releases'
ADDON = HOME / 'blender' / 'bloodblender'


def run(*a, cwd=HOME, **k):
    return subprocess.run([str(x) for x in a], cwd=cwd, check=True, text=True, stdout=subprocess.PIPE, **k).stdout.strip()


def one(path, pattern):
    return '.'.join(re.search(pattern, (HOME / path).read_text(encoding='utf-8')).groups())


def version():
    all_ = {p: one(p, r) for p, r in (('viewer/package.blood', r'version: "([\d.]+)"'), ('viewer/update.blood', r'VERSION: str = "([\d.]+)"'),
                                      ('blender/bloodblender/__init__.py', r'"version": \((\d+), (\d+), (\d+)\)'))}
    if len(set(all_.values())) != 1: sys.exit(f'the versions differ: {all_}')
    return all_.popitem()[1]


def sha(b): return hashlib.sha256(b).hexdigest()


def patch(old, new):
    """zstd with the old program as what came before, as `zstd --patch-from`. Level 19 with large tables."""
    C = zstd.CompressionParameter
    wide = max(20, max(len(old), len(new)).bit_length() + 1)
    before = zstd.ZstdDict(old, is_raw=True).as_prefix
    p = zstd.compress(new, options={C.compression_level: 19, C.window_log: wide, C.hash_log: 26, C.chain_log: 26}, zstd_dict=before)
    if zstd.decompress(p, zstd_dict=before, options={zstd.DecompressionParameter.window_log_max: wide}) != new: sys.exit('a patch does not give the new program')
    return p


def build(v):
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    exe, plain = OUT / 'BloodBlender.exe', OUT / 'plain.exe'
    run('blood', 'build', 'bloodblender.main', '--release', '-o', plain)
    print(run(sys.executable, HOME / 'viewer' / 'icon' / 'stamp.py', plain))
    run(plain, '--windowed', exe)
    for _ in range(50):  # A virus scanner may hold it for a moment.
        try: plain.unlink(); break
        except PermissionError: time.sleep(0.2)
    new = exe.read_bytes()
    for name in {os.environ['USERNAME'], pathlib.Path.home().name}:
        if name.lower().encode() in new.lower() or name.lower().encode('utf-16-le') in new.lower(): sys.exit('the program has the name of this computer\'s user in it')
    with zipfile.ZipFile(OUT / 'BloodBlender-addon.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        for f in ('__init__.py', 'ai.py', 'bake.py', 'NOTICES.txt'): z.write(ADDON / f, f'bloodblender/{f}')
        z.write(exe, 'bloodblender/BloodBlender.exe')
    lines = []
    (OUT / 'patches').mkdir()
    for d in sorted(KEPT.glob('*/BloodBlender.exe'), key=lambda p: tuple(map(int, p.parent.name.split('.'))), reverse=True):
        if d.parent.name == v: continue
        old = d.read_bytes()
        name = f'{d.parent.name}-to-{v}.zpatch'
        p = patch(old, new)
        (OUT / 'patches' / name).write_bytes(p)
        lines.append({'from': d.parent.name, 'from_sha256': sha(old), 'url': f'https://raw.githubusercontent.com/{REPO}/patches/{name}', 'size': len(p)})
        print(f'patch from {d.parent.name}: {len(p) / 1000:.0f} KB')
    (OUT / 'patches.json').write_text(json.dumps(lines, indent=1), encoding='utf-8')
    print(f'{v}: {len(new) / 1e6:.1f} MB, {sha(new)}')


def publish(v, notes):
    if run('git', 'status', '--porcelain'): sys.exit('there are changes that are not committed')
    run('git', 'fetch', '-q', 'origin')
    if run('git', 'rev-parse', 'HEAD') != run('git', 'rev-parse', 'origin/main'): sys.exit('this commit is not on GitHub')
    if (KEPT / v).exists(): sys.exit(f'{v} was published before')
    build(v)
    patches = list((OUT / 'patches').iterdir())
    if patches:
        with tempfile.TemporaryDirectory() as t:
            for p in patches: shutil.copy(p, t)
            run('git', 'init', '-q', '-b', 'patches', cwd=t)
            for k in ('user.name', 'user.email'): run('git', 'config', k, run('git', 'config', k), cwd=t)
            run('git', 'add', '-A', cwd=t)
            run('git', 'commit', '-q', '-m', f'Patches to {v}', cwd=t)
            run('git', 'push', '-q', '-f', f'https://github.com/{REPO}.git', 'patches', cwd=t)
    # Kept first: a release without its kept program could never be a patch's start.
    (KEPT / v).mkdir(parents=True)
    shutil.copy(OUT / 'BloodBlender.exe', KEPT / v)
    print(run('gh', 'release', 'create', f'v{v}', OUT / 'BloodBlender.exe', OUT / 'BloodBlender-addon.zip', OUT / 'patches.json',
              '-R', REPO, '--target', run('git', 'rev-parse', 'HEAD'), '--title', f'BloodBlender {v}', '--notes-file', notes))
    up = {a['name']: a['digest'] for a in json.loads(run('gh', 'release', 'view', f'v{v}', '-R', REPO, '--json', 'assets'))['assets']}
    if up.get('BloodBlender.exe') != 'sha256:' + sha((OUT / 'BloodBlender.exe').read_bytes()): sys.exit('what is on GitHub is not what was built; older releases stay')
    for r in json.loads(run('gh', 'release', 'list', '-R', REPO, '--limit', '100', '--json', 'tagName')):
        if r['tagName'] != f'v{v}': run('gh', 'release', 'delete', r['tagName'], '-R', REPO, '--yes', '--cleanup-tag'); print('removed', r['tagName'])


if '--publish' in sys.argv: publish(version(), pathlib.Path(sys.argv[sys.argv.index('--publish') + 1]).resolve(strict=True))
else: build(version())
