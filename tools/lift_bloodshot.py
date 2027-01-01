"""Takes out of Bloodshot the solvers and instruments that BloodBlender calls, and what those need, and nothing else.

    python tools/lift_bloodshot.py CLONE [INTO]   from a clone of Bloodshot into vendor/bloodshot

Bloodshot is a studio for Apple and Linux, written for an older Blood. This leaves its drawing side and its tests out,
and gives the few names that moved since their new ones (vendor/bloodshot/names.txt). The code is otherwise unchanged,
but for FIXES and WORDS below.
It starts from every `bloodshot.` name in viewer/ and asks `blood check` what is still missing.
"""
import collections, json, pathlib, re, shutil, subprocess, sys, tempfile

HOME = pathlib.Path(__file__).resolve().parent.parent
FOLDERS = ['core', 'geometry', 'shading', 'scene', 'character', 'sim', 'stage', 'audio', 'edit']
PACKAGE = '''/// The solvers and instruments of Bloodshot that BloodBlender uses, by Anomaly (MIT). `tools/lift_bloodshot.py` made
/// this from {what}.
Package {{
    name: "bloodshot"
    caps: [.Fs, .Clock, .Env, .Stdio, .Scheduler]
    deps: [
{deps}
    ]
}}
'''
DEP = {n: f'Dep {{ name: "{n}", source: .Blood }}' for n in ('abi', 'ui.tokens', 'audio', 'audio.sfx', 'timeline', 'materials', 'motion', 'color', 'noise', 'math')}
DEP['ui'] = 'Dep { name: "ui", source: .Blood, allow_ffi: true, allow_callbacks: ["blood_ui_live_relayout_cb"] }'
KEEP = {'names.txt'}
# A file that leans on its tests, which are left out: what it needs of them, and the calls that only test.
FIXES = {'sim/pyro/dust_solver_bounds.blood': (r'(?m)^\s*dustsdf_assert_dry_solids\(.*\n', '''
priv struct DustSdfSphere { priv center: V3, priv radius: f32 }
impl SdfField for DustSdfSphere {
    fn dist(f: DustSdfSphere, p: V3) -> f32 { p.sub(f.center).length() - f.radius }
}
''')}

# Words that are changed, and have to be there. Bloodshot's brightest stars are never smaller than a third of the moon,
# which suits a small sky. Here they are as fine as the picture allows. And rays through clouds start at different
# depths and take more than 24 steps, or thin clouds have stripes.
WORDS = {
    'shading/texture/sky_hdr_night.blood': [('clamp_finite(st.texel_rad * cells * 0.62, 0.055, 0.11, 0.07)', 'clamp_finite(st.texel_rad * cells * 0.62, 0.004, 0.11, 0.07)')],
    'shading/texture/sky_hdr_clouds.blood': [('else if n > 24u32 { 24u32 }', 'else if n > 512u32 { 512u32 }'), ('''    for s in 0u32..steps {
        let frac = (s.to_f32() + 0.5) * inv_steps
''', '''    let start = cloud_hash2((dir.x * 65536.0).to_i32(), (dir.z * 65536.0).to_i32(), 7u32)
    for s in 0u32..steps {
        let frac = (s.to_f32() + start) * inv_steps
''')],
}


def ported(text, names):
    """Without tests, and with the names of today."""
    text = re.sub(r'(?ms)(?:^(?://|@)[^\n]*\n)*^test "(?:[^"\\]|\\.)*"[^\n]*\{\n.*?^\}(?:\n|\Z)', '', text)
    text = re.sub(r'(?m)(?:^(?://|@)[^\n]*\n)*^test "(?:[^"\\]|\\.)*"[^\n]*\}(?:\n|\Z)', '', text)
    for a, b in names.items(): text = re.sub(r'(?<![\w.])' + re.escape(a) + r'(?![A-Za-z0-9_])', b, text)
    return text


def bare(text):
    """The code alone, so that a word in a comment or a string pulls nothing in."""
    return re.sub(r'//[^\n]*|"(?:[^"\\\n]|\\.)*"', ' ', text)


DEF = re.compile(r'(?m)^(?:@\w+(?:\([^\n]*?\))?\s+)*(?:pub |priv )?(?:move )?(?:fn|struct|enum|const|trait|type|union|newtype|error|effect)\s+([A-Za-z_][\w.]*)')


class Lift:
    def __init__(self, clone, into, names):
        self.into, self.text, self.code = into, {}, {}
        self.where, self.methods = collections.defaultdict(set), collections.defaultdict(set)  # By full name; by the last word alone.
        for d in FOLDERS:
            for f in sorted((clone / 'src' / d).rglob('*.blood')):
                if f.name.endswith('_tests.blood') or f.name == 'package.blood': continue
                r = f.relative_to(clone / 'src').as_posix(); t = ported(f.read_text(encoding='utf-8'), names)
                if r in FIXES and 'struct DustSdfSphere' not in t: t = re.sub(FIXES[r][0], '', t) + FIXES[r][1]
                for a, b in WORDS.get(r, []):
                    if t.count(a) != 1: sys.exit(f'{r} has changed: look at WORDS')
                    t = t.replace(a, b)
                self.text[r], self.code[r] = t, bare(t)
                space = re.search(r'(?m)^namespace bloodshot(?:\.([\w.]+))?', self.code[r]); space = space[1] + '.' if space and space[1] else ''
                for n in DEF.findall(self.code[r]):
                    self.where[space + n].add(r); self.methods[n.rsplit('.', 1)[-1]].add(r)
        self.taken = set()

    def take(self, files):
        for f in files:
            self.taken.add(f); (self.into / f).parent.mkdir(parents=True, exist_ok=True); (self.into / f).write_text(self.text[f], encoding='utf-8', newline='\n')

    def find(self, name, by):
        """Where a name stands that the file `by` lacks: in its own namespace, in the package, or as a type's method."""
        space = re.search(r'(?m)^namespace bloodshot\.([\w.]+)', self.code.get(by, ''))
        for n in ([f'{space[1]}.{name}'] if space else []) + [name, name.rsplit('.', 1)[0]]:
            if self.where.get(n): return self.where[n]
        return set()

    def missing(self, out):
        found = set()
        for line in out.replace('\\', '/').splitlines():
            by = re.search(r'vendor/bloodshot/([\w/]+\.blood):', line); by = by[1] if by else ''
            if m := re.search(r'unbound_name: (?:bloodshot\.)?([\w.]+)', line): found |= self.find(m[1], by)
            elif m := re.search(r'no method `?\.(\w+)`? on `(?:bloodshot\.)?([\w.]+)', line): found |= self.find(f'{m[2]}.{m[1]}', by) - self.taken or (self.methods[m[1]] if len(self.methods[m[1]]) < 4 else set())
        return found - self.taken


def lift(clone, into, root=HOME, names=None, what='a clone', quiet=False):
    """The answer is whether the viewer builds on it, and what the check said last."""
    names = names if names is not None else dict(l.split() for l in (into / 'names.txt').read_text(encoding='utf-8').splitlines() if ' ' in l and not l.startswith('#'))
    for p in into.iterdir():
        if p.name not in KEEP: shutil.rmtree(p) if p.is_dir() else p.unlink()
    shutil.copy(clone / 'LICENSE', into / 'LICENSE')
    l = Lift(clone, into, names); package = lambda: PACKAGE.format(what=what, deps='\n'.join('        ' + DEP[d] for d in DEP if d in ('ui', 'ui.tokens', 'audio', 'audio.sfx') or any(re.search(r'(?<![\w.])' + re.escape(d) + r'\.', l.code[f]) for f in l.taken)))
    seeds = ''.join(bare(f.read_text(encoding='utf-8')) for f in (root / 'viewer').glob('*.blood')); start = set()
    for n in set(re.findall(r'(?<![\w.])bloodshot\.([A-Za-z_]\w*(?:\.\w+)?)', seeds)):
        start |= l.find(n, '')
        start |= l.find(n.split('.')[0], '')
    l.take(start)
    for turn in range(120):
        (into / 'package.blood').write_text(package(), encoding='utf-8', newline='\n')
        subprocess.run(['blood', 'pkg', 'lock'], cwd=root, capture_output=True)
        r = subprocess.run(['blood', 'check', 'viewer'], cwd=root, capture_output=True, text=True, encoding='utf-8'); out = r.stdout + r.stderr
        if 'ok: check' in out: break
        more = l.missing(out)
        if not quiet: print(turn, len(l.taken), 'files, then', sorted(more)[:5])
        if not more: return False, out
        l.take(more)
    f = [into / x for x in l.taken]; print(f'  {len(f)} of {len(l.text)} files, {sum(x.stat().st_size for x in f) // 1024} KB')
    return 'ok: check' in out, out


if __name__ == '__main__':
    clone = pathlib.Path(sys.argv[1]); into = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else HOME / 'vendor' / 'bloodshot'
    commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=clone, capture_output=True, text=True).stdout.strip()
    good, out = lift(clone, into, what=f'commit {commit}')
    print('builds' if good else out[:3000]); sys.exit(not good)
