"""In-process AnimeStudio/.NET interop for local Endfield asset extraction."""
from __future__ import annotations

import ctypes
from pathlib import Path
import struct
import threading

_RUNTIME = None
_RUNTIME_LOCK = threading.RLock()


class DecodedClip(ctypes.Structure):
    _fields_ = [
        ('values', ctypes.POINTER(ctypes.c_float)),
        ('values_count', ctypes.c_int),
        ('times', ctypes.POINTER(ctypes.c_float)),
        ('times_count', ctypes.c_int),
    ]


class AnimeStudioRuntime:
    """Lazy singleton wrapping pythonnet coreclr and the native ACL library."""

    def __init__(self, tool_dir: Path) -> None:
        self.tool_dir = Path(tool_dir)
        self.bin_dir = self.tool_dir / 'bin'
        if not self.bin_dir.is_dir() and (self.tool_dir.parent / 'bin').is_dir():
            self.bin_dir = self.tool_dir.parent / 'bin'
        runtime_config = self.bin_dir / 'AnimeStudio.CLI.runtimeconfig.json'
        if not runtime_config.is_file():
            raise FileNotFoundError(f'missing AnimeStudio runtimeconfig: {runtime_config}')
        from pythonnet import load
        load(runtime='coreclr', runtime_config=str(runtime_config))
        from System import Enum
        from System.Reflection import Assembly
        self.Assembly = Assembly
        self.Enum = Enum
        self.core_assembly = Assembly.LoadFrom(str(self.bin_dir / 'AnimeStudio.dll'))
        self.gui_assembly = Assembly.LoadFrom(str(self.bin_dir / 'AnimeStudio.GUI.dll'))
        import AnimeStudio
        self.AnimeStudio = AnimeStudio
        self.archive_type = self.gui_assembly.GetType('AnimeStudio.GUI.EndfieldVfsArchive', True)
        self.acl = ctypes.CDLL(str(self.bin_dir / 'AnimeStudio.ACL.DB.dll'))
        self.acl.DecompressTracks.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(DecodedClip),
        ]
        self.acl.DecompressTracks.restype = None
        self.acl.Dispose.argtypes = [ctypes.POINTER(DecodedClip)]
        self.acl.Dispose.restype = None

    def open_vfs(self, game_dir: Path):
        return self.archive_type.GetMethod('Open').Invoke(None, [str(game_dir)])

    def new_assets_manager(self):
        manager = self.AnimeStudio.AssetsManager()
        manager.Game = self.AnimeStudio.Game(
            self.AnimeStudio.GameType.ArknightsEndfield,
            'ArknightsEndfield',
            self.Enum.ToObject(self.AnimeStudio.GameCategory, 0),
        )
        manager.Silent = True
        return manager

    def load_files(self, manager, paths: list[str]) -> None:
        from System import Array, String
        manager.LoadFiles(Array[String](list(paths)))


def animestudio_runtime(tool_dir: Path) -> AnimeStudioRuntime:
    global _RUNTIME
    with _RUNTIME_LOCK:
        if _RUNTIME is None:
            _RUNTIME = AnimeStudioRuntime(tool_dir)
        return _RUNTIME


def _aligned_buffer(data: bytes) -> tuple[ctypes.Array, int]:
    buf = ctypes.create_string_buffer(len(data) + 16)
    aligned = (ctypes.addressof(buf) + 15) & ~15
    if data:
        ctypes.memmove(aligned, data, len(data))
    return buf, aligned


def decompress_acl_tracks(
    runtime: AnimeStudioRuntime,
    data: bytes,
) -> tuple[list[float], list[float]]:
    """Decode one raw ACL compressed-tracks buffer through the shipped native DB library."""
    data_buf, data_ptr = _aligned_buffer(data)
    db_buf, db_ptr = _aligned_buffer(b'\0')
    try:
        decoded = DecodedClip()
        runtime.acl.DecompressTracks(data_ptr, db_ptr, None, ctypes.byref(decoded))
        if decoded.values_count <= 0 or decoded.times_count <= 0:
            raise ValueError('ACL decode produced no values')
        value_bytes = ctypes.string_at(
            ctypes.cast(decoded.values, ctypes.c_void_p),
            decoded.values_count * 4,
        )
        time_bytes = ctypes.string_at(
            ctypes.cast(decoded.times, ctypes.c_void_p),
            decoded.times_count * 4,
        )
        values = list(struct.unpack(f'<{decoded.values_count}f', value_bytes))
        times = list(struct.unpack(f'<{decoded.times_count}f', time_bytes))
        runtime.acl.Dispose(ctypes.byref(decoded))
        return values, times
    finally:
        # ctypes buffers must remain alive until the native call has completed.
        data_buf = db_buf = None
