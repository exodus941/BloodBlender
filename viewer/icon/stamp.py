"""python stamp.py program.exe: puts icon.ico into a Windows program. Copies of it, exported EXEs too, keep it."""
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
group = struct.pack('<HHH', 0, 1, n)
for i in range(n):
    size, at = struct.unpack_from('<II', ico, 6 + i * 16 + 8)
    group += ico[6 + i * 16:6 + i * 16 + 8] + struct.pack('<IH', size, i + 1)
    if not k.UpdateResourceW(h, 3, i + 1, 1033, ico[at:at + size], size): sys.exit(f'icon {i}: {ctypes.get_last_error()}')
if not k.UpdateResourceW(h, 14, 1, 1033, group, len(group)) or not k.EndUpdateResourceW(h, False): sys.exit(f'not written: {ctypes.get_last_error()}')
print('stamped', n, 'sizes')
