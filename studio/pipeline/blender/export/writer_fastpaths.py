"""Scoped fast paths for the installed EFF writer, with stock fallbacks."""
from __future__ import annotations

import copy
from contextlib import contextmanager
from functools import lru_cache
from hashlib import sha256
import inspect
import struct
from types import SimpleNamespace


# Both optimizations rely on internal writer contracts. Unknown revisions must
# use the original implementation until verified against real package exports.
_SKIN = '3258333af27720f1429adb69464d4b661f887417fb824dddb10d0c0312fbceb6'
_MESH = '335a319026eeec8c519862a94beb08e5156bac2cda2e0b07bfa16010391eb6e9'


@lru_cache(maxsize=8)
def _verified(fn, digest):
    try:
        return sha256(inspect.getsource(fn).strip().encode()).hexdigest() == digest
    except (OSError, TypeError):
        return False


class _SkinObject:
    def __init__(self, obj, vertices):
        self._obj = obj
        self.data = SimpleNamespace(vertices=vertices, loops=())

    def __getattr__(self, key):
        return getattr(self._obj, key)

    def __getitem__(self, key):
        return self._obj[key]


def bind_skin(writer, obj, armature, source, cache, rows, **kwargs):
    if rows and armature is not None and len(source) >= 1024 and _verified(writer, _SKIN):
        result = _bind_patterns(writer, obj, armature, source, cache, rows, **kwargs)
        if result is not None:
            return result
    return writer(obj, armature, source, cache, **kwargs)


def _bind_patterns(writer, obj, armature, source, cache, rows, **kwargs):
    # Preserve even unused vertices for palette construction. Only compact the
    # list of exported influences, never the writer's bone/source metadata.
    if len(rows) != len(obj.data.vertices):
        return None
    distinct = dict.fromkeys(rows)
    if len(distinct) * 3 > len(rows):
        return None  # Rebuilding mostly unique influences costs more than RNA.
    representatives = []
    for index, key in enumerate(distinct):
        distinct[key] = index
        groups = [SimpleNamespace(group=g, weight=w)
                  for g, w in struct.iter_unpack('<If', key[4:]) if w > 0]
        if not groups:
            return None  # Preserve the writer's unweighted vertex checks.
        representatives.append(SimpleNamespace(index=index, groups=groups))
    order = [distinct[rows[i]] for i in source]
    unique = list(dict.fromkeys(order))
    try:
        result = writer(_SkinObject(obj, representatives), armature, unique, cache, **kwargs)
    except ValueError:
        return None  # Preserve original vertex numbers in diagnostics.
    if len(result[0]) != len(unique):
        return None
    bound = dict(zip(unique, result[0]))
    return ([bound[i] for i in order], *result[1:])


_REPLACED_ARRAYS = {'m_BindPose', 'm_BoneNameHashes', 'm_BonesAABB', 'm_IndexBuffer'}


def _clone(node, *, discard=False):
    # Value nodes are mutable, but the compiled schema and packed bytes are
    # read-only during native_mesh. Share those, not the mutable containers.
    value = copy.copy(node)
    if discard and node.schema.type == 'Array':
        # The writer calls set_items unconditionally. It only needs the schema.
        value.data = []
    elif isinstance(node.data, dict):
        value.data = {k: _clone(v, discard=discard or k in _REPLACED_ARRAYS)
                      for k, v in node.data.items()}
    elif isinstance(node.data, list):
        value.data = [_clone(v) for v in node.data]
    return value


class _Template:
    def __init__(self, tree):
        self.tree = tree

    def __deepcopy__(self, memo):
        return _clone(self.tree)


def native_mesh_builder(build):
    """Compact only templates whose writer replaces the discarded arrays."""
    if not _verified(build, _MESH):
        return build

    def compact(tree, author, name):
        return build(_Template(tree), author, name)
    return compact


@contextmanager
def compact_templates(native):
    original = getattr(native, 'native_mesh_fields', None)
    if original is None:
        yield
        return
    wrappers = {}

    def fields(modules, *args, **kwargs):
        build = modules['mesh'].native_mesh
        if build not in wrappers:
            compact = native_mesh_builder(build)
            if compact is not build:
                wrappers[build] = SimpleNamespace(native_mesh=compact)
        if build in wrappers:
            modules = dict(modules, mesh=wrappers[build])
        return original(modules, *args, **kwargs)

    native.native_mesh_fields = fields
    try:
        yield
    finally:
        native.native_mesh_fields = original
