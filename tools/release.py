"""Makes a release: python tools/release.py [--publish notes.md] [--take NAME] [--keep NAME]
With --upstream it only does step 4. With --tools it packs Blood and what it needs of LLVM into preview/, for computers that do
not have them, and writes its checksum into the program. Do that once for each version of Blood, before a release.

Without --publish it builds everything into preview/release and sends nothing. With it:
1. refuses changes that are not committed, or a commit that is not on GitHub,
2. checks that the program, the add-on and the package have one version, and that no name of this computer's user is
   in the program,
3. makes a patch from every program published before. They are kept in %LOCALAPPDATA%/bloodblender-releases, because
   only the published file itself can be a patch's start. Never delete or rebuild one,
4. looks for newer releases of the projects in vendor/upstream.json. It tries each with ours and says what breaks,
   and stops until it is told `--take NAME` or `--keep NAME`,
5. puts the patches on the branch `patches`, which has no history, and the program, the add-on and the list of patches
   on the release,
6. removes older releases, but never those of the tools.
Needs Python 3.14 or later for zstd, LLVM and Blood on PATH, and gh.
"""
import ast, compression.zstd as zstd, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile, time, zipfile

REPO = 'exodus941/BloodBlender'
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import lift_bloodshot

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


def newest(u):
    """A project's newest version and its commit: of its releases, or of the branch that we follow."""
    if u['follow'] != 'release':
        commit = run('git', 'ls-remote', f"https://github.com/{u['repo']}.git", 'refs/heads/' + u['follow']).split()[0]
        return f"{u['follow']} at {commit[:7]}", commit
    tags = {}
    for line in run('git', 'ls-remote', '--tags', f"https://github.com/{u['repo']}.git").splitlines():
        commit, ref = line.split('\t')
        m = re.fullmatch(r'refs/tags/v(\d+)\.(\d+)\.(\d+)(\^\{\})?', ref)
        if m: tags[tuple(map(int, m.groups()[:3]))] = commit  # The peeled line comes last, and is the commit itself.
    v = max(tags)
    return 'v' + '.'.join(map(str, v)), tags[v]


def tests(where, what):
    """The names of the tests that fail there, and whether everything could be built."""
    # A test run passes over what does not build, so everything has to build first.
    c = subprocess.run(['blood', 'check', what], cwd=where, text=True, capture_output=True, encoding='utf-8')
    if 'ok: check' not in c.stdout + c.stderr: return [], False, c.stdout + c.stderr
    r = subprocess.run(['blood', 'test', what], cwd=where, text=True, capture_output=True, encoding='utf-8')
    out = r.stdout + r.stderr
    done = re.search(r'passed=(\d+) failed=(\d+)', out)
    return sorted(set(re.findall(r"rerun: blood test '([^']+)'", out))), bool(done) and int(done[1]) > 0, out


def upstream(take=(), keep=()):
    """Tries the newest release of each project we build on. The answer is whether nothing is left to decide."""
    file, clear = HOME / 'vendor' / 'upstream.json', True
    all_ = json.loads(file.read_text(encoding='utf-8'))
    for name, u in all_.items():
        tag, commit = newest(u)
        if commit == u['commit']: print(f"{name}: {u['release']} is the newest"); continue
        print(f"{name}: {tag} is out, we have {u['release']}")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
            t = pathlib.Path(t)
            run('git', 'clone', '-q', f"https://github.com/{u['repo']}.git", t / 'new')
            run('git', 'checkout', '-q', commit, cwd=t / 'new')
            ours = t / 'ours'
            shutil.copytree(HOME, ours, ignore=shutil.ignore_patterns('.git', 'scenes', 'exports', 'preview', '*.exe', '*.zip', '.blood'))
            there = ours / u['into']
            fails, whats = {}, (u['into'], 'viewer')
            if u.get('patch'):
                # Ours with our changes: whether those still fit. Then it is taken by hand, built with `--retina` and compared.
                r = subprocess.run(['git', 'apply', '--3way', '--check', str(HOME / u['patch'])], cwd=t / 'new', capture_output=True, text=True)
                print('  our changes still fit: take it by hand' if r.returncode == 0 else '  OUR CHANGES NO LONGER FIT:\n    ' + '\n    '.join(r.stderr.splitlines()[:8]))
                if name in keep: print('  kept as it is, as asked')
                else: clear = False
                continue
            if u.get('lifted'):
                # Only what we call is taken out of it, by the compiler's own account, and its tests stay behind.
                good, out = lift_bloodshot.lift(t / 'new', there, root=ours, what=tag, quiet=True); whats = ('viewer',)
                if not good: fails['lift'] = ['it cannot be taken out:'] + [l for l in out.splitlines() if 'rejected' in l][:12]
            else:
                for f in there.glob('*.blood'):
                    if f.name != 'package.blood': f.unlink()
                for a, b in u['files'].items():
                    for f in (t / 'new').glob(a): (there / b).mkdir(parents=True, exist_ok=True); shutil.copy(f, there / b)
            for what in () if fails else whats:
                bad, built, out = tests(ours, what)
                bad = [b for b in bad if b not in u['known_failures']]
                if not built: fails[what] = ['it does not build:'] + [l for l in out.splitlines() if 'rejected' in l or 'error' in l][:12]
                elif bad: fails[what] = bad
            for what, bad in fails.items(): print(f'  BREAKS {what}:', *bad, sep='\n    ')
            if not fails: print('  works with ours')
            if name in take:
                if fails: sys.exit(f'{name} {tag} is not taken while it breaks something')
                shutil.rmtree(HOME / u['into']); shutil.copytree(there, HOME / u['into'])
                u.update(release=tag, commit=commit); file.write_text(json.dumps(all_, indent=2) + '\n', encoding='utf-8')
                print(f'  taken. Read its changes, test and commit'); clear = False
            elif name in keep: print('  kept as it is, as asked')
            else: clear = False
    return clear


def named(flag): return [b for a, b in zip(sys.argv, sys.argv[1:]) if a == flag]


def same_looks():
    """The film looks stand in the window and in the add-on. Their numbers have to agree."""
    tree = ast.parse((ADDON / 'film.py').read_text(encoding='utf-8'))
    there = next(n.value for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == 'LOOKS')
    theirs = {k.value: {} if isinstance(v, ast.Dict) else {a.arg: ast.literal_eval(a.value) for a in v.keywords} for k, v in zip(there.keys, there.values)}
    text = (HOME / 'viewer' / 'film_look.blood').read_text(encoding='utf-8')
    names = json.loads('[' + re.search(r'STOCKS: \[str; \d+\] = \[(.*?)\]', text)[1] + ']')
    ours = {names[int(i)]: {a: float(b) for a, b in re.findall(r'(\w+): (-?[\d.]+)', body)} for i, body in re.findall(r'^        (\d+) => Stock \{ (.*?) \}', text, re.M)}
    odd = [n for n in names if ours.get(n, {}) != theirs.get(n)]
    if odd or list(theirs) != names: sys.exit(f'the film looks differ between film_look.blood and film.py: {odd or names}')


def same_sounds():
    """So do the sounds."""
    tree = ast.parse((ADDON / 'foley.py').read_text(encoding='utf-8'))
    theirs = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign) and n.targets[0].id == 'SOUNDS')
    text = (HOME / 'viewer' / 'sound.blood').read_text(encoding='utf-8')
    if json.loads('[' + re.search(r'SOUNDS: \[str; \d+\] = \[(.*?)\]', text)[1] + ']') != theirs: sys.exit('the sounds differ between sound.blood and foley.py')


def build(v):
    same_looks()
    same_sounds()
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
        for f in [*sorted(p.name for p in ADDON.glob('*.py')), 'NOTICES.txt']: z.write(ADDON / f, f'bloodblender/{f}')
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


def toolbox():
    """The file of tools for this version of Blood, and the checksum that the program asks for."""
    v = one('viewer/update.blood', r'TOOLS: str = "([\d.]+)"')
    return v, HOME / 'preview' / f'tools-{v}.bin', one('viewer/toolbox.blood', r'TOOLS_SHA: str = "(\w*)"')


def pack_tools():
    v, to, _ = toolbox()
    if f'{v}' not in run('blood', '--version'): sys.exit(f'this is not Blood {v}')
    blood, files = pathlib.Path(shutil.which('blood')).resolve().parents[1], {}
    for name in ('blood', 'clang', 'wasm-ld'): files[f'bin/{name}.exe'] = pathlib.Path(shutil.which(name)).resolve()
    for p in (blood / 'share' / 'blood').rglob('*'):
        if p.is_file() and p.relative_to(blood / 'share' / 'blood').parts[0].startswith('std-store'): files[p.relative_to(blood).as_posix()] = p
    for name in ('LICENSE', 'THIRD-PARTY-NOTICES.md', 'UNICODE-LICENSE.txt'): files[f'blood-{name}'] = blood / name
    files['llvm-LICENSE.txt'] = HOME / 'vendor' / 'LLVM-LICENSE.txt'
    all_ = b''.join(len(n.encode()).to_bytes(4, 'little') + n.encode() + len(d).to_bytes(4, 'little') + d for n, d in ((n, p.read_bytes()) for n, p in sorted(files.items())))
    C = zstd.CompressionParameter
    to.parent.mkdir(exist_ok=True)
    to.write_bytes(zstd.compress(all_, options={C.compression_level: 17, C.window_log: 27, C.nb_workers: 8, C.content_size_flag: 1}))
    p = HOME / 'viewer' / 'toolbox.blood'
    p.write_text(re.sub(r'TOOLS_SHA: str = "\w*"', f'TOOLS_SHA: str = "{sha(to.read_bytes())}"', p.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    print(f'{len(files)} files, {len(all_) / 1e6:.0f} MB, packed {to.stat().st_size / 1e6:.0f} MB')


def retina_file():
    v = one('viewer/update.blood', r'RETINA: str = "(\d+)"')
    return v, HOME / 'preview' / f'retina-{v}.bin', one('viewer/toolbox.blood', r'RETINA_SHA: str = "(\w*)"')


def pack_retina():
    """Builds `vendor/retina` with the Blood it is written for, and puts it in one file with the denoiser and all licences."""
    tools = pathlib.Path(os.environ.get('RETINA_TOOLS', r'E:\Acquired\retina\.tools'))  # blood 0.0.23, oidn 2.5.1, vksdk, as its entorno.ps1 wants them
    v, to, _ = retina_file()
    at = HOME / 'preview' / 'retina'
    if (at / '.tools').exists(): (at / '.tools').rmdir()  # A link: what it leads to stays.
    shutil.rmtree(at, ignore_errors=True)
    shutil.copytree(HOME / 'vendor' / 'retina', at)
    run('cmd', '/c', 'mklink', '/J', at / '.tools', tools)
    run('powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', at / 'shaders.ps1', cwd=at)
    run(tools / 'blood' / 'bin' / 'blood.exe', 'build', 'bloodblender.main', '-o', 'retina.exe', cwd=at)
    files = {'retina.exe': at / 'retina.exe', **{f'shaders/{p.name}': p for p in (at / 'shaders').glob('*.spv')}}
    for name in ('OpenImageDenoise.dll', 'OpenImageDenoise_core.dll', 'OpenImageDenoise_device_cuda.dll', 'tbb12.dll'): files[name] = tools / 'oidn' / 'bin' / name
    for p in (at / 'LICENSE', at / 'THIRD_PARTY.md', at / 'CHANGES.md', *(at / 'LICENSES').iterdir()): files[f'licences/retina-{p.name}'] = p
    for p in (tools / 'oidn' / 'doc').glob('*.txt'): files[f'licences/oidn-{p.name}'] = p
    (at / '.tools').rmdir()
    data = {n: p.read_bytes() for n, p in sorted(files.items())}
    for name in {os.environ['USERNAME'], pathlib.Path.home().name}:
        for n, d in data.items():
            if name.lower().encode() in d.lower(): sys.exit(f'{n} has the name of this computer\'s user in it')
    all_ = b''.join(len(n.encode()).to_bytes(4, 'little') + n.encode() + len(d).to_bytes(4, 'little') + d for n, d in data.items())
    C = zstd.CompressionParameter
    to.write_bytes(zstd.compress(all_, options={C.compression_level: 17, C.window_log: 27, C.nb_workers: 8, C.content_size_flag: 1}))
    p = HOME / 'viewer' / 'toolbox.blood'
    p.write_text(re.sub(r'RETINA_SHA: str = "\w*"', f'RETINA_SHA: str = "{sha(to.read_bytes())}"', p.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    print(f'{len(files)} files, {len(all_) / 1e6:.0f} MB, packed {to.stat().st_size / 1e6:.0f} MB')


def ship(tag, file, want, title, notes, how):
    """Puts a file on GitHub, if it is not there, and makes sure that it is the one the program wants."""
    if not file.exists() or sha(file.read_bytes()) != want: sys.exit(f'{file.name} is not the one the program asks for: run {how}, commit, and start again')
    if tag not in [r['tagName'] for r in json.loads(run('gh', 'release', 'list', '-R', REPO, '--limit', '100', '--json', 'tagName'))]:
        print(run('gh', 'release', 'create', tag, file, '-R', REPO, '--prerelease', '--latest=false', '--title', title, '--notes', notes))
    up = {a['name']: a['digest'] for a in json.loads(run('gh', 'release', 'view', tag, '-R', REPO, '--json', 'assets'))['assets']}
    if up.get(file.name) != 'sha256:' + want: sys.exit(f'{file.name} on GitHub is not the one the program asks for')


def ship_retina():
    v, file, want = retina_file()
    ship(f'retina-{v}', file, want, f'Retina for BloodBlender, build {v}', 'Retina by BenGFly (MIT) with the changes in vendor/retina/bloodblender.patch, and Intel Open Image Denoise 2.5.1 (Apache 2.0). BloodBlender fetches this by itself, once, on a computer with an NVIDIA card. All licences are in the file.', '--retina')


def ship_tools():
    """Puts the tools on GitHub, if this version's are not there, and makes sure that they are the ones the program wants."""
    v, file, want = toolbox()
    if not file.exists() or sha(file.read_bytes()) != want: sys.exit('the tools are not those the program asks for: run --tools, commit, and start again')
    if f'tools-{v}' not in [r['tagName'] for r in json.loads(run('gh', 'release', 'list', '-R', REPO, '--limit', '100', '--json', 'tagName'))]:
        print(run('gh', 'release', 'create', f'tools-{v}', file, '-R', REPO, '--prerelease', '--latest=false', '--title', f'Build tools, Blood {v}',
                  '--notes', 'Blood and the parts of LLVM that it builds with. BloodBlender fetches this by itself, once. Blood is under the MIT licence, and LLVM under Apache 2.0 with LLVM exceptions; both texts are in the file.'))
    up = {a['name']: a['digest'] for a in json.loads(run('gh', 'release', 'view', f'tools-{v}', '-R', REPO, '--json', 'assets'))['assets']}
    if up.get(file.name) != 'sha256:' + want: sys.exit('the tools on GitHub are not those the program asks for')


def publish(v, notes):
    if run('git', 'status', '--porcelain'): sys.exit('there are changes that are not committed')
    run('git', 'fetch', '-q', 'origin')
    if run('git', 'rev-parse', 'HEAD') != run('git', 'rev-parse', 'origin/main'): sys.exit('this commit is not on GitHub')
    if (KEPT / v).exists(): sys.exit(f'{v} was published before')
    if not upstream(named('--take'), named('--keep')): sys.exit('decide on the newer releases above first')
    ship_tools()
    ship_retina()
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
        if r['tagName'] != f'v{v}' and not r['tagName'].startswith(('tools-', 'retina-')): run('gh', 'release', 'delete', r['tagName'], '-R', REPO, '--yes', '--cleanup-tag'); print('removed', r['tagName'])


if '--upstream' in sys.argv: sys.exit(0 if upstream(named('--take'), named('--keep')) else 1)
elif '--tools' in sys.argv: pack_tools()
elif '--retina' in sys.argv: pack_retina()
elif '--publish' in sys.argv: publish(version(), pathlib.Path(sys.argv[sys.argv.index('--publish') + 1]).resolve(strict=True))
else: build(version())
