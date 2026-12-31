"""Turns AMD's FSR 3 upscaler shaders into viewer/fsr_shaders.blood.

    python vendor/fsr3/build.py <FidelityFX-SDK v1.1.4> <bnaga>

Needs glslang on PATH. AMD's files are read, never changed. The edits below are the whole difference:
  - image atomics become atomics in a buffer, which WGSL has;
  - the pyramid that needed one workgroup to see what others wrote is two dispatches;
  - images that are only written say so, and formats that shaders and textures disagreed on now agree.
"""
import pathlib, re, subprocess, sys, tempfile

sdk, bnaga = pathlib.Path(sys.argv[1]) / 'sdk', sys.argv[2]
here = pathlib.Path(__file__).resolve().parent
gpu = sdk / 'include/FidelityFX/gpu'
work = pathlib.Path(tempfile.mkdtemp())


def swap(text, old, new, count=1):
    found = text.count(old)
    if found != count:
        sys.exit(f'expected {count} of, found {found}: {old[:90]}')
    return text.replace(old, new)


def cut(text, start, end, new):
    a = text.index(start)
    b = text.index(end, a)
    return text[:a] + new + text[b:]


c = (gpu / 'fsr3upscaler/ffx_fsr3upscaler_callbacks_glsl.h').read_text(encoding='utf-8')
c = swap(c, 'binding = 1000)', 'binding = 30)')
c = swap(c, 'binding = 1001)', 'binding = 31)')
c = swap(c, 'FSR3UPSCALER_BIND_UAV_LUMA_HISTORY, rgba8)', 'FSR3UPSCALER_BIND_UAV_LUMA_HISTORY, rgba16f)')
c = swap(c, 'FSR3UPSCALER_BIND_UAV_UPSCALED_OUTPUT /* app controlled format */)', 'FSR3UPSCALER_BIND_UAV_UPSCALED_OUTPUT, rgba16f)')
c = cut(c, 'layout (set = 0, binding = FSR3UPSCALER_BIND_SRV_RECONSTRUCTED_PREV_NEAREST_DEPTH)', '#endif', '''\
layout (set = 0, binding = FSR3UPSCALER_BIND_SRV_RECONSTRUCTED_PREV_NEAREST_DEPTH, std430) readonly buffer was_near_t { uint was_near[]; };
FfxFloat32 LoadReconstructedPrevDepth(FfxInt32x2 p)
{
    if (any(lessThan(p, ivec2(0))) || any(greaterThanEqual(p, RenderSize()))) { return 0.0; }
    return uintBitsToFloat(was_near[p.y * RenderSize().x + p.x]);
}
''')
c = cut(c, 'layout (set = 0, binding = FSR3UPSCALER_BIND_UAV_RECONSTRUCTED_PREV_NEAREST_DEPTH, r32ui)', '#endif\n\n#if defined(FSR3UPSCALER_BIND_UAV_DILATED_DEPTH)', '''\
layout (set = 0, binding = FSR3UPSCALER_BIND_UAV_RECONSTRUCTED_PREV_NEAREST_DEPTH, std430) buffer was_near_t { uint was_near[]; };
void StoreReconstructedDepth(FfxInt32x2 p, FfxFloat32 fDepth)
{
    atomicMax(was_near[p.y * RenderSize().x + p.x], floatBitsToUint(fDepth));
}
''')
# The pyramid: which levels exist, and who may read the sixth.
a = c.index('#if defined(FSR3UPSCALER_BIND_UAV_SPD_MIPS_LEVEL_0)    && \\')
b = c.index('#endif // #if defined(FFX_GPU)', a)
c = c[:a] + '''\
#if defined(PYRAMID)
#if PYRAMID == 0
layout (set = 0, binding = 5, rg16f) writeonly uniform image2D rw_spd_mip0;
layout (set = 0, binding = 6, rg16f) writeonly uniform image2D rw_spd_mip1;
layout (set = 0, binding = 7, rg16f) writeonly uniform image2D rw_spd_mip2;
layout (set = 0, binding = 8, rg16f) writeonly uniform image2D rw_spd_mip3;
layout (set = 0, binding = 9, rg16f) writeonly uniform image2D rw_spd_mip4;
#endif
#if PYRAMID == 2
layout (set = 0, binding = 10) uniform texture2D r_spd_mip5;
FfxFloat32x2 RWLoadPyramid(FfxInt32x2 p, FfxUInt32 index)
{
    if (any(greaterThanEqual(p, textureSize(r_spd_mip5, 0)))) { return vec2(0.0); }
    return texelFetch(r_spd_mip5, p, 0).xy;
}
void StorePyramid(FfxInt32x2 p, FfxFloat32x2 v, FfxUInt32 index) { }
#else
layout (set = 0, binding = 10, rg16f) writeonly uniform image2D rw_spd_mip5;
FfxFloat32x2 RWLoadPyramid(FfxInt32x2 p, FfxUInt32 index) { return vec2(0.0); }
void StorePyramid(FfxInt32x2 p, FfxFloat32x2 v, FfxUInt32 index)
{
#if PYRAMID == 0
    if (index == 0) { imageStore(rw_spd_mip0, p, vec4(v, 0.0, 0.0)); }
    if (index == 1) { imageStore(rw_spd_mip1, p, vec4(v, 0.0, 0.0)); }
    if (index == 2) { imageStore(rw_spd_mip2, p, vec4(v, 0.0, 0.0)); }
    if (index == 3) { imageStore(rw_spd_mip3, p, vec4(v, 0.0, 0.0)); }
    if (index == 4) { imageStore(rw_spd_mip4, p, vec4(v, 0.0, 0.0)); }
#endif
    if (index == 5) { imageStore(rw_spd_mip5, p, vec4(v, 0.0, 0.0)); }
}
#endif
void SPD_IncreaseAtomicCounter(inout FfxUInt32 n) { }
void SPD_ResetAtomicCounter() { }
#endif

''' + c[b:]
# Only the locks and the exposure are both read and written.
lines = []
for line in c.split('\n'):
    if re.search(r'\) uniform image2D\s', line) and 'rw_new_locks' not in line and 'rw_frame_info' not in line:
        line = line.replace(') uniform image2D', ') writeonly uniform image2D')
    lines.append(line)
c = '\n'.join(lines)

(work / 'fsr3upscaler').mkdir()
for f in (gpu / 'fsr3upscaler').glob('*.h'):
    (work / 'fsr3upscaler' / f.name).write_text(f.read_text(encoding='utf-8'), encoding='utf-8')
(work / 'fsr3upscaler/ffx_fsr3upscaler_callbacks_glsl.h').write_text(c, encoding='utf-8')

luma = work / 'fsr3upscaler/ffx_fsr3upscaler_luma_pyramid.h'
t = luma.read_text(encoding='utf-8')
# The first dispatch has no use for the exposure, nor the second for depth.
t = swap(t, '''    else if (index == 0) {
        StoreFarthestDepthMip1(pix, outValue[DEPTH_IN_METERS]);
    }
''', '''#if PYRAMID == 1
    else if (index == 0) {
        StoreFarthestDepthMip1(pix, outValue[DEPTH_IN_METERS]);
    }
#endif
#if PYRAMID == 2
''', 2 if t.count('StoreFarthestDepthMip1') == 2 else 1)
ends = re.compile(r'(            StoreFrameInfo\([^;]*\);\n        \}\n    \})\n')
t, n = ends.subn(r'\1\n#endif\n', t)
if n < 1:
    sys.exit('the exposure store moved')
luma.write_text(t, encoding='utf-8')

BIND = '#define FSR3UPSCALER_BIND_'
HEAD = '''#version 450
#extension GL_GOOGLE_include_directive : require
#extension GL_EXT_samplerless_texture_functions : require
'''
TAIL = '''
layout (local_size_x = 256) in;
void main()
{
    uint i = gl_LocalInvocationIndex;
    uvec2 at = ffxRemapForWaveReduction(i % 64);
    uint x = at.x + 8 * ((i >> 6) % 2); uint y = at.y + 8 * (i >> 7);
'''
FIRST = '''    SpdDownsampleMips_0_1(x, y, gl_WorkGroupID.xy, i, MipCount(), 0);
    SpdDownsampleNextFour(x, y, gl_WorkGroupID.xy, i, 2, min(MipCount(), 6), 0);
}
'''
SECOND = '''    SpdDownsampleMips_6_7(x, y, MipCount(), 0);
    SpdDownsampleNextFour(x, y, uvec2(0), i, 8, MipCount(), 0);
}
'''


def pyramid(kind, header, binds, body):
    return HEAD + f'#define PYRAMID {kind}\n#define FFX_SPD_NO_WAVE_OPERATIONS\n' + ''.join(f'{BIND}{n} {i}\n' for n, i in binds) + f'''
#include "fsr3upscaler/ffx_fsr3upscaler_callbacks_glsl.h"
#include "fsr3upscaler/ffx_fsr3upscaler_common.h"
#include "fsr3upscaler/ffx_fsr3upscaler_{header}.h"
''' + TAIL + body


own = {
    'luma_pyramid': pyramid(1, 'luma_pyramid', [('SRV_CURRENT_LUMA', 0), ('SRV_FARTHEST_DEPTH', 1), ('UAV_FARTHEST_DEPTH_MIP1', 3), ('CB_FSR3UPSCALER', 11), ('CB_SPD', 12)], FIRST),
    'exposure': pyramid(2, 'luma_pyramid', [('SRV_CURRENT_LUMA', 0), ('SRV_FARTHEST_DEPTH', 1), ('UAV_FRAME_INFO', 3), ('CB_FSR3UPSCALER', 11), ('CB_SPD', 12)], SECOND),
    'shading_change_pyramid': pyramid(0, 'shading_change_pyramid', [('SRV_CURRENT_LUMA', 0), ('SRV_PREVIOUS_LUMA', 1), ('SRV_DILATED_MOTION_VECTORS', 2), ('SRV_INPUT_EXPOSURE', 3), ('CB_FSR3UPSCALER', 11), ('CB_SPD', 12)], FIRST),
}
passes = ['prepare_inputs', 'luma_pyramid', 'exposure', 'shading_change_pyramid', 'shading_change', 'prepare_reactivity', 'luma_instability', 'accumulate', 'rcas']
notice = (sdk.parent / 'LICENSE.txt').read_text(encoding='utf-8', errors='replace').replace('\r', '').strip()
(here / 'LICENSE.txt').write_text(notice + '\n', encoding='utf-8', newline='\n')
out = ['/// AMD FidelityFX Super Resolution 3.1 upscaler, as WGSL. Made by vendor/fsr3/build.py: do not edit.\n'
       '/// Copyright (C) 2024 Advanced Micro Devices, Inc. MIT licence, in vendor/fsr3/LICENSE.txt.\nnamespace bloodblender\n']
for p in passes:
    src = work / f'{p}.comp'
    if p in own:
        src.write_text(own[p], encoding='utf-8')
    else:
        text = (sdk / f'src/backends/vk/shaders/fsr3upscaler/ffx_fsr3upscaler_{p}_pass.glsl').read_text(encoding='utf-8')
        src.write_text(text.replace('#extension GL_EXT_shader_image_load_formatted : require', ''), encoding='utf-8')
    options = dict(GPU=1, GLSL=1, HALF=0)
    fsr = dict(LOW_RESOLUTION_MOTION_VECTORS=1, HDR_COLOR_INPUT=1, INVERTED_DEPTH=1, REPROJECT_USE_LANCZOS_TYPE=0, UPSAMPLE_USE_LANCZOS_TYPE=2,
               JITTERED_MOTION_VECTORS=0, APPLY_SHARPENING=1, UPSAMPLE_SAMPLERS_USE_DATA_HALF=0, ACCUMULATE_SAMPLERS_USE_DATA_HALF=0,
               REPROJECT_SAMPLERS_USE_DATA_HALF=0, POSTPROCESSLOCKSTATUS_SAMPLERS_USE_DATA_HALF=0)
    defines = [f'-DFFX_{k}={v}' for k, v in options.items()] + [f'-DFFX_FSR3UPSCALER_OPTION_{k}={v}' for k, v in fsr.items()]
    # Never with -Os: it takes unused members out of the constants, and WGSL then puts the rest elsewhere.
    r = subprocess.run(['glslang', '-V', '--target-env', 'vulkan1.2', '-S', 'comp', *defines, f'-I{work}', f'-I{work}/fsr3upscaler', f'-I{gpu}', str(src), '-o', str(work / f'{p}.spv')], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'{p}: glslang: {r.stdout[-1500:]}{r.stderr}')
    r = subprocess.run([bnaga, '--compact', '--entry-point', 'main', str(work / f'{p}.spv'), str(work / f'{p}.wgsl')], capture_output=True, text=True)
    if r.returncode:
        sys.exit(f'{p}: bnaga: {r.stdout}{r.stderr}')
    w = (work / f'{p}.wgsl').read_text(encoding='utf-8')
    if '"#' in w:
        sys.exit(f'{p}: the text would end early')
    if 'cbFSR3UPSCALER_t {' in w:
        members = w[w.index('cbFSR3UPSCALER_t {'):].split('}')[0].count(':')
        if members != 23:
            sys.exit(f'{p}: {members} of 23 constants are left')
    found = re.findall(r'@group\(0\) @binding\((\d+)\)\s*var(?:<([^>]*)>)? (\w+): ([^;]+);', w)
    print(p, len(w) // 1024, 'KB', '; '.join(f'{b} {n}: {t}' for b, s, n, t in sorted(found, key=lambda x: int(x[0]))))
    out.append(f'pub const FSR_{p.upper()}: str = r#"\n{w}"#\n')
(here.parent.parent / 'viewer/fsr_shaders.blood').write_text('\n'.join(out), encoding='utf-8', newline='\n')
print('work files in', work)
