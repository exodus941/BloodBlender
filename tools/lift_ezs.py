"""Takes the shaders and the model of EZS-Core over: python tools/lift_ezs.py FOLDER-OF-EZS-CORE

Its HLSL becomes SPIR-V (dxc) and that WGSL (naga), so nothing is typed over by hand, and a newer EZS-Core is one run away. What
comes out is `viewer/smooth/*.wgsl` in one file, `viewer/rife_shaders.blood`, and the model as `viewer/smooth/flownet.bin`. DXC
(with SPIR-V) and naga are found on PATH or by the variables DXC and NAGA.

Bindings: t0 to t7 are 0 to 7, u0 and u1 are 10 and 11, b0 and b1 are 20 and 21."""
import os, pathlib, re, shutil, subprocess, sys, tempfile

home, src = pathlib.Path(__file__).resolve().parents[1], pathlib.Path(sys.argv[1]).resolve(strict=True)
dxc, naga = (os.environ.get(n.upper()) or shutil.which(n) or sys.exit(f'{n} is missing') for n in ('dxc', 'naga'))
variants = (src / 'src/shaders/variants.rs').read_text(encoding='utf-8')
rows = re.findall(r'\("(\w+)", "rife\.hlsl", "(\w+)", "cs_5_0", &\[(.*?)\]\)', variants)
# The repair of wrong motion is off in EZS-Core unless one asks for it, and `analyze` finds cuts in films that are played.
want = [(n, e, dict(re.findall(r'\("(\w+)", "(\w+)"\)', d))) for n, e, d in rows if not n.startswith('fix_') and n != 'analyze']
hlsl = (src / 'src/shaders/rife.hlsl').read_text(encoding='utf-8')
# Three numbers on their own, where WGSL wants a vector to start at 16 bytes.
if 'float3 TPAD;' not in hlsl: sys.exit('the time block changed')
hlsl = hlsl.replace('float3 TPAD;', 'float TPAD0; float TPAD1; float TPAD2;')
# The last pass draws into a picture there. Here it writes the picture's numbers, blue first, as the window takes them.
hlsl += '''
#ifdef FINAL
RWStructuredBuffer<uint> Shown : register(u0);
[numthreads(8, 8, 1)]
void draw(uint3 id : SV_DispatchThreadID)
{
    if (id.x >= OW || id.y >= OH) return;
    const uint4 c = (uint4)(ps_final(float4(id.xy + 0.5, 0.0, 1.0)) * 255.0 + 0.5);
    Shown[id.y * OW + id.x] = c.b | (c.g << 8) | (c.r << 16) | (c.a << 24);
}
#endif
'''
want.append(('final', 'draw', {'FINAL': '1'}))
out = []
with tempfile.TemporaryDirectory() as t:
    t = pathlib.Path(t)
    (t / 'rife.hlsl').write_text(hlsl, encoding='utf-8')
    for name, entry, defines in want:
        spv, wgsl = t / f'{name}.spv', t / f'{name}.wgsl'
        for cmd in ([dxc, '-spirv', '-HV', '2018', '-T', 'cs_6_0', '-E', entry, *(f'-D{k}={v}' for k, v in defines.items()), '-fvk-u-shift', '10', '0', '-fvk-b-shift', '20', '0', '-fvk-use-dx-layout', '-O3', '-Fo', spv, t / 'rife.hlsl'],
                    [naga, spv, wgsl]):
            r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True)
            if r.returncode: sys.exit(f'{name}: {(r.stderr or r.stdout)[:1500]}')
        # A binding and its name on one line, as `reads_of` looks for them.
        code = re.sub(r'(@binding\(\d+\))\s*\n', r'\1 ', wgsl.read_text(encoding='utf-8'))
        if '"#' in code: sys.exit(f'{name} cannot be a raw string')
        out.append((name, entry, code))
commit = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=src, capture_output=True, text=True).stdout.strip() or 'unknown'
text = f'''/// The shaders of EZS-Core {commit} by mhassan999 (RIFE v4.15 lite of Practical-RIFE), put into WGSL by `tools/lift_ezs.py`. Not
/// to be changed by hand.
namespace bloodblender

/// A shader by its name there: its entry point and its code.
pub fn rife_shader(name: str) -> (str, str) {{
    match name {{
'''
for name, entry, _ in out: text += f'        "{name}" => ("{entry}", RIFE_{name.upper()})\n'
text += '        _ => ("", "")\n    }\n}\n'
for name, _, code in out: text += f'\npriv const RIFE_{name.upper()}: str = r#"{code}"#\n'
(home / 'viewer/rife_shaders.blood').write_text(text, encoding='utf-8', newline='\n')
(home / 'smooth').mkdir(exist_ok=True)
shutil.copy(src / 'assets/rife-v4.15-lite/flownet.bin', home / 'smooth/flownet.bin')
shutil.copy(src / 'assets/rife-v4.15-lite/LICENSE-Practical-RIFE.txt', home / 'smooth/LICENSE-Practical-RIFE.txt')
print(len(out), 'shaders,', len(text) // 1024, 'KB,', (home / 'smooth/flownet.bin').stat().st_size // 1024, 'KB of model, EZS-Core', commit)
