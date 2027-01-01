"""python stamp.py program.exe: puts icon.ico, the Blender add-on, the kit and the smoothing model into a Windows
program. Copies of it keep them."""
import ctypes, pathlib, struct, sys
from ctypes import wintypes as w
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.BeginUpdateResourceW.restype = w.HANDLE
k.UpdateResourceW.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, w.WORD, ctypes.c_char_p, w.DWORD]
k.EndUpdateResourceW.argtypes = [w.HANDLE, w.BOOL]
ico = (pathlib.Path(__file__).resolve().parent / 'icon.ico').read_bytes()
n = struct.unpack_from('<HHH', ico)[2]
h = k.BeginUpdateResourceW(sys.argv[1], False)
if not h: sys.exit(f'cannot open it: {ctypes.get_last_error()}')
# The add-on's files, each name and content behind its length. `carried` in update.blood reads them.
addon, parts = pathlib.Path(__file__).resolve().parents[2] / 'blender' / 'bloodblender', b''
# Every part of the add-on, the one that starts it last.
for name in [*sorted(p.name for p in addon.glob('*.py') if p.name != '__init__.py'), 'NOTICES.txt', '__init__.py']:
    data = (addon / name).read_bytes()
    parts += struct.pack('<I', len(name)) + name.encode() + struct.pack('<I', len(data)) + data
if not k.UpdateResourceW(h, 10, 100, 1033, parts, len(parts)): sys.exit(f'add-on: {ctypes.get_last_error()}')
# The kit that recipes are built with, packed the same way.
home, kit = pathlib.Path(__file__).resolve().parents[2], b''
for name, path in (('kit/kit.blood', 'kit/kit.blood'), ('kit/package.blood', 'kit/package.blood'), ('host/host.blood', 'studio/host.blood'), ('blender.txt', 'studio/blender.txt')):
    data = (home / path).read_bytes().replace(b'\r\n', b'\n')
    kit += struct.pack('<I', len(name)) + name.encode() + struct.pack('<I', len(data)) + data
if not k.UpdateResourceW(h, 10, 102, 1033, kit, len(kit)): sys.exit(f'kit: {ctypes.get_last_error()}')
# The model of EZS Smooth Motion.
smooth = (home / "smooth" / "flownet.bin").read_bytes()
if not k.UpdateResourceW(h, 10, 101, 1033, smooth, len(smooth)): sys.exit(f'smoothing: {ctypes.get_last_error()}')
group = struct.pack('<HHH', 0, 1, n)
for i in range(n):
    size, at = struct.unpack_from('<II', ico, 6 + i * 16 + 8)
    group += ico[6 + i * 16:6 + i * 16 + 8] + struct.pack('<IH', size, i + 1)
    if not k.UpdateResourceW(h, 3, i + 1, 1033, ico[at:at + size], size): sys.exit(f'icon {i}: {ctypes.get_last_error()}')
if not k.UpdateResourceW(h, 14, 1, 1033, group, len(group)) or not k.EndUpdateResourceW(h, False): sys.exit(f'not written: {ctypes.get_last_error()}')
print('stamped', n, 'sizes and', len(parts), 'bytes of add-on and', len(smooth), 'of smoothing')
