"""Share identical author mesh/material resources between Format-3 Parts.

A mod with many texture/colour variants exports the same draw geometry once per
variant: Rossi_Bunny ships 2567 mesh resources that decode to 94 distinct author
snapshots (1.59 GB of duplicated payload).  The runtime streams every resource
when the character loads, which makes the first spawn slow and can leave
materials on their native fallback until a reload.

Format 3 lets several Parts reference one ``[Mesh*]`` section, so this pass
groups mesh sections by their author payload (and skeleton), rewrites every
Part to the first section of the group and deletes the redundant files.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import itertools
import math
import re
import struct
from pathlib import Path

from studio.core.effmesh_io import unwrap_effmesh_bytes
from studio.core.effres import EffresError, read_mesh_resource_meta
from studio.pipeline.efmi.vanilla_base import _kv, _read_ini, _Section, _set_kv, _write_ini

__all__ = [
    'dedupe_material_resources', 'dedupe_mesh_resources', 'dedupe_part_sections',
    'dedupe_resource_package', 'prune_noop_switches',
]

_HEADER = struct.Struct('<16sIIQQ32s')
_ENVELOPE_MAGIC = b'EFF_AUTHOR_FILE3'
_EFFMESH_MAGIC = b'EFFMESH\x00'
_MATERIAL_KIND = 2
#: A section id as ``mod.ini`` values name it.
_SECTION_ID_RE = re.compile(r'[A-Za-z0-9_.-]+')


def _package_ini(root: Path) -> Path | None:
    for name in ('mod.ini', 'mod.ini.off'):
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


def _author_digest(path: Path) -> bytes | None:
    """Hash the unwrapped EFFMESH author snapshot of one mesh envelope.

    Only the author snapshot is hashed: the native (Unity) buffer can contain a
    few bytes of per-resource padding that differ between two exports of the
    same geometry, while the editable snapshot is byte-identical.  Unwrapping
    v7 zlib-compressed snapshots ensures v6 and v7 encodings of identical
    geometry produce the same digest.
    """
    snapshot: bytes | None = None
    try:
        meta = read_mesh_resource_meta(path)
    except (EffresError, OSError):
        meta = None
    if meta is not None and meta.author_bytes > 0:
        try:
            with path.open('rb') as stream:
                stream.seek(meta.author_offset)
                candidate = stream.read(meta.author_bytes)
        except OSError:
            return None
        if len(candidate) == meta.author_bytes:
            snapshot = candidate
    if snapshot is None:
        try:
            raw = path.read_bytes()
        except OSError:
            return None
        if len(raw) <= _HEADER.size:
            return None
        magic, _version, kind, metadata_bytes, payload_bytes, _digest = (
            _HEADER.unpack(raw[: _HEADER.size])
        )
        if magic != _ENVELOPE_MAGIC or kind != 1:
            return None
        start = _HEADER.size + metadata_bytes
        end = start + payload_bytes
        if start < 0 or end > len(raw):
            return None
        payload = raw[start:end]
        index = payload.find(_EFFMESH_MAGIC)
        if index < 0:
            return None
        snapshot = payload[index:]
    try:
        unwrapped = unwrap_effmesh_bytes(snapshot)
    except ValueError:
        return None
    return hashlib.sha256(unwrapped).digest()


def dedupe_mesh_resources(package: Path | str) -> list[dict[str, object]]:
    """Rewrite Parts onto shared Mesh sections and delete duplicate resources."""
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[bytes, str], list[tuple[_Section, str]]] = {}
    for section in sections:
        if not section.name.startswith('Mesh'):
            continue
        relative = _kv(section, 'path')
        if not relative:
            continue
        digest = _author_digest(root / relative)
        if digest is None:
            continue
        key = (digest, _kv(section, 'skeleton'))
        groups.setdefault(key, []).append((section, relative))
    rewritten = 0
    removed_sections: set[str] = set()
    removed_files: set[str] = set()
    mesh_remap: dict[str, str] = {}
    saved = 0
    for rows in groups.values():
        if len(rows) < 2:
            continue
        # The keeper is the least id, not the first in the file: the file
        # order follows the order the exporter met the Parts in.
        keeper, keeper_relative = min(rows, key=lambda row: row[0].name)
        for section, relative in rows:
            if section.name == keeper.name:
                continue
            mesh_remap[section.name] = keeper.name
            removed_sections.add(section.name)
            if relative != keeper_relative:
                removed_files.add(relative)
                try:
                    saved += (root / relative).stat().st_size
                except OSError:
                    pass
    if not removed_sections:
        return []
    for part in sections:
        if part.name.startswith('Part'):
            target = mesh_remap.get(_kv(part, 'mesh'))
            if target is not None:
                _set_kv(part, 'mesh', target)
                rewritten += 1
    remaining = [section for section in sections if section.name not in removed_sections]
    _write_ini(ini_path, header, remaining, crlf)
    for relative in removed_files:
        try:
            (root / relative).unlink(missing_ok=True)
        except OSError:
            pass
    return [{
        'unique_meshes': len(groups),
        'removed_meshes': len(removed_sections),
        'rewritten_parts': rewritten,
        'removed_bytes': saved,
    }]


def _material_signature(
    path: Path, section: _Section
) -> tuple[bytes, tuple[tuple[str, str], ...]] | None:
    """Hash a material payload plus its ini-side texture/property overrides."""
    raw = path.read_bytes()
    if len(raw) <= _HEADER.size:
        return None
    magic, _version, kind, metadata_bytes, payload_bytes, _digest = (
        _HEADER.unpack(raw[: _HEADER.size])
    )
    if magic != _ENVELOPE_MAGIC or kind != _MATERIAL_KIND:
        return None
    start = _HEADER.size + metadata_bytes
    end = start + payload_bytes
    if start < 0 or end > len(raw):
        return None
    payload = hashlib.sha256(raw[start:end]).digest()
    lines = tuple(
        sorted(
            (key, value)
            for key, value in (
                line.partition('=')[::2] for line in section.lines
            )
            if key != 'path'
        )
    )
    return payload, lines


def dedupe_material_resources(package: Path | str) -> list[dict[str, object]]:
    """Collapse Material sections that differ only by their resource id/path."""
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[bytes, tuple[tuple[str, str], ...]], list[tuple[_Section, str]]] = {}
    for section in sections:
        if not section.name.startswith('Material'):
            continue
        relative = _kv(section, 'path')
        if not relative:
            continue
        try:
            signature = _material_signature(root / relative, section)
        except OSError:
            continue
        if signature is not None:
            groups.setdefault(signature, []).append((section, relative))
    rewritten = 0
    removed_sections: set[str] = set()
    removed_files: set[str] = set()
    remapped: dict[str, str] = {}
    saved = 0
    for rows in groups.values():
        if len(rows) < 2:
            continue
        keeper, keeper_relative = min(rows, key=lambda row: row[0].name)
        for section, relative in rows:
            if section.name == keeper.name:
                continue
            removed_sections.add(section.name)
            remapped[section.name] = keeper.name
            if relative != keeper_relative:
                removed_files.add(relative)
                try:
                    saved += (root / relative).stat().st_size
                except OSError:
                    pass
    if not removed_sections:
        return []
    for part in sections:
        if part.name.startswith('Part'):
            target = remapped.get(_kv(part, 'material'))
            if target is not None:
                _set_kv(part, 'material', target)
                rewritten += 1
    remaining = [section for section in sections if section.name not in removed_sections]
    # Keep a resource if anything outside a Part still names it explicitly.
    # Whole ids only: a removed ``MaterialX_0`` is a substring of a kept
    # ``MaterialX_0_2`` the rewritten Parts name (庄方宜墨韵).
    referenced = {
        token
        for section in remaining
        for line in section.lines
        for token in _SECTION_ID_RE.findall(line.partition('=')[2])
    }
    kept_sections = removed_sections & referenced
    if kept_sections:
        removed_sections -= kept_sections
        remaining = [section for section in sections if section.name not in removed_sections]
        removed_files = {
            _kv(section, 'path')
            for section in sections
            if section.name in removed_sections and _kv(section, 'path')
        }
    _write_ini(ini_path, header, remaining, crlf)
    for relative in removed_files:
        try:
            (root / relative).unlink(missing_ok=True)
        except OSError:
            pass
    return [{
        'unique_materials': len(groups),
        'removed_materials': len(removed_sections),
        'rewritten_parts': rewritten,
        'removed_bytes': saved,
        'remapped': {k: v for k, v in sorted(remapped.items()) if k not in kept_sections},
    }]


def dedupe_part_sections(package: Path | str) -> list[dict[str, object]]:
    """Remove Parts whose every key/value equals another Part's.

    Only Parts that are identical in all keys merge (a differing ``visible=``
    keeps both: the condition may be the only thing telling two pass branches
    apart).  Run after the mesh and material passes, so Parts of one payload
    already name the same ``mesh=`` and ``material=`` sections.  The Part of
    a group with the least id stays (not the first in the file, whose order
    follows the exporter's traversal); every ``parts=`` list that names a
    removed one drops it.
    """
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return []
    header, sections, crlf = _read_ini(ini_path)
    groups: dict[tuple[tuple[str, str], ...], list[_Section]] = {}
    for section in sections:
        if not section.name.startswith('Part'):
            continue
        groups.setdefault(_part_body(section), []).append(section)
    removed: set[str] = set()
    for rows in groups.values():
        keeper = min(section.name for section in rows)
        removed.update(section.name for section in rows if section.name != keeper)
    if not removed:
        return []
    # ``parts=`` lists are rewritten below; a duplicate named by any other
    # line is referenced by something this pass does not rewrite, so it stays.
    referenced = '\n'.join(
        line
        for section in sections
        if section.name not in removed
        for line in section.lines
        if not line.strip().startswith('parts=')
    )
    removed -= {name for name in removed if name in referenced}
    remaining = [section for section in sections if section.name not in removed]
    rewritten = 0
    for section in remaining:
        names = [item.strip() for item in (_kv(section, 'parts') or '').split(',') if item.strip()]
        if not any(name in removed for name in names):
            continue
        _set_kv(section, 'parts', ','.join(name for name in names if name not in removed))
        rewritten += 1
    _write_ini(ini_path, header, remaining, crlf)
    return [{
        'unique_parts': len(groups),
        'removed_parts': len(removed),
        'rewritten_parts_lists': rewritten,
    }]


def _part_body(section: _Section) -> tuple[tuple[str, str], ...]:
    body = []
    for line in section.lines:
        key, _sep, value = line.partition('=')
        if line.strip():
            body.append((key.strip(), value.strip()))
    return tuple(sorted(body))


_VAR_TOKEN_RE = re.compile(r'\$[A-Za-z_][A-Za-z0-9_]*')
_KEY_DOMAIN_RE = re.compile(r'(\$switch_[A-Za-z0-9_]+)\s*=\s*(-?\d+(?:\s*,\s*-?\d+)*)')
_KEY_ANY_VAR_RE = re.compile(r'(\$[A-Za-z_][A-Za-z0-9_]*)\s*=\s*(-?\d+(?:\s*,\s*-?\d+)*)')
_VIS_TOKEN_RE = re.compile(
    r'\s*(?:(\|\||&&|==|!=|<=|>=|[!<>()\-+])|(\$[A-Za-z_][A-Za-z0-9_]*)|(\d+(?:\.\d+)?))'
)
_MAX_OTHER_VARS = 8
_MAX_ENV_COMBINATIONS = 16384


class _VisParseError(ValueError):
    """Raised when a ``visible=`` expression uses unsupported syntax."""


@dataclass(frozen=True)
class _Lit:
    value: int | float


@dataclass(frozen=True)
class _Var:
    name: str


@dataclass(frozen=True)
class _Unary:
    op: str
    operand: _Expr


@dataclass(frozen=True)
class _Binary:
    op: str
    left: _Expr
    right: _Expr


_Expr = _Lit | _Var | _Unary | _Binary


def _tokenize_visible(text: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    pos = 0
    length = len(text)
    while pos < length:
        match = _VIS_TOKEN_RE.match(text, pos)
        if match is None:
            raise _VisParseError(f'unexpected token at offset {pos}: {text[pos:pos + 16]!r}')
        op, var, num = match.groups()
        if op is not None:
            tokens.append(('OP', op))
        elif var is not None:
            tokens.append(('VAR', var))
        elif num is not None:
            tokens.append(('NUM', num))
        pos = match.end()
    return tokens


class _VisParser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self._tokens = tokens
        self._pos = 0

    def _peek(self) -> tuple[str, str] | None:
        if self._pos < len(self._tokens):
            return self._tokens[self._pos]
        return None

    def _consume(self) -> tuple[str, str]:
        tok = self._tokens[self._pos]
        self._pos += 1
        return tok

    def parse(self) -> _Expr:
        if not self._tokens:
            raise _VisParseError('empty expression')
        node = self._parse_or()
        if self._pos != len(self._tokens):
            raise _VisParseError(f'trailing token: {self._tokens[self._pos]!r}')
        return node

    def _parse_or(self) -> _Expr:
        node = self._parse_and()
        while (tok := self._peek()) == ('OP', '||'):
            self._consume()
            node = _Binary('||', node, self._parse_and())
        return node

    def _parse_and(self) -> _Expr:
        node = self._parse_cmp()
        while (tok := self._peek()) == ('OP', '&&'):
            self._consume()
            node = _Binary('&&', node, self._parse_cmp())
        return node

    def _parse_cmp(self) -> _Expr:
        node = self._parse_unary()
        while (tok := self._peek()) is not None and tok[0] == 'OP' and tok[1] in (
            '==', '!=', '<', '<=', '>', '>='
        ):
            op = self._consume()[1]
            node = _Binary(op, node, self._parse_unary())
        return node

    def _parse_unary(self) -> _Expr:
        tok = self._peek()
        if tok is not None and tok[0] == 'OP' and tok[1] in ('!', '-', '+'):
            op = self._consume()[1]
            return _Unary(op, self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self) -> _Expr:
        tok = self._peek()
        if tok is None:
            raise _VisParseError('unexpected end of expression')
        kind, value = tok
        if kind == 'NUM':
            self._consume()
            return _Lit(float(value) if '.' in value else int(value))
        if kind == 'VAR':
            self._consume()
            return _Var(value)
        if kind == 'OP' and value == '(':
            self._consume()
            node = self._parse_or()
            if self._peek() != ('OP', ')'):
                raise _VisParseError('missing closing parenthesis')
            self._consume()
            return node
        raise _VisParseError(f'unexpected token: {tok!r}')


def _parse_visible(text: str) -> _Expr:
    return _VisParser(_tokenize_visible(text)).parse()


def _collect_vars(node: _Expr) -> frozenset[str]:
    if isinstance(node, _Var):
        return frozenset({node.name})
    if isinstance(node, _Lit):
        return frozenset()
    if isinstance(node, _Unary):
        return _collect_vars(node.operand)
    return _collect_vars(node.left) | _collect_vars(node.right)


def _eval_expr(node: _Expr, env: dict[str, int | float]) -> int | float:
    if isinstance(node, _Lit):
        return node.value
    if isinstance(node, _Var):
        return env[node.name]
    if isinstance(node, _Unary):
        val = _eval_expr(node.operand, env)
        if node.op == '!':
            return 0 if val else 1
        if node.op == '-':
            return -val
        return +val
    if node.op == '&&':
        return 1 if (_eval_expr(node.left, env) and _eval_expr(node.right, env)) else 0
    if node.op == '||':
        return 1 if (_eval_expr(node.left, env) or _eval_expr(node.right, env)) else 0
    left = _eval_expr(node.left, env)
    right = _eval_expr(node.right, env)
    if node.op == '==':
        return 1 if left == right else 0
    if node.op == '!=':
        return 1 if left != right else 0
    if node.op == '<':
        return 1 if left < right else 0
    if node.op == '<=':
        return 1 if left <= right else 0
    if node.op == '>':
        return 1 if left > right else 0
    return 1 if left >= right else 0


def _is_bool_expr(node: _Expr) -> bool:
    if isinstance(node, _Lit):
        return node.value in (0, 1) and not isinstance(node.value, bool) or node.value in (0, 1)
    if isinstance(node, _Unary):
        return node.op == '!'
    if isinstance(node, _Binary):
        return True
    return False


def _simplify_expr(
    node: _Expr, var: str, value: int, *, bool_ctx: bool = True
) -> _Expr:
    if isinstance(node, _Lit):
        return node
    if isinstance(node, _Var):
        return _Lit(value) if node.name == var else node
    if isinstance(node, _Unary):
        operand = _simplify_expr(node.operand, var, value, bool_ctx=(node.op == '!'))
        if isinstance(operand, _Lit):
            if node.op == '!':
                return _Lit(0 if operand.value else 1)
            if node.op == '-':
                return _Lit(-operand.value)
            return _Lit(+operand.value)
        if node.op == '!' and isinstance(operand, _Unary) and operand.op == '!':
            if bool_ctx or _is_bool_expr(operand.operand):
                return operand.operand
        return _Unary(node.op, operand)
    is_logical = node.op in ('&&', '||')
    left = _simplify_expr(node.left, var, value, bool_ctx=is_logical)
    right = _simplify_expr(node.right, var, value, bool_ctx=is_logical)
    if isinstance(left, _Lit) and isinstance(right, _Lit):
        return _Lit(_eval_expr(_Binary(node.op, left, right), {}))
    if node.op == '&&':
        if isinstance(left, _Lit):
            if not left.value:
                return _Lit(0)
            if bool_ctx or _is_bool_expr(right):
                return right
        if isinstance(right, _Lit):
            if not right.value:
                return _Lit(0)
            if bool_ctx or _is_bool_expr(left):
                return left
    elif node.op == '||':
        if isinstance(left, _Lit):
            if left.value:
                return _Lit(1)
            if bool_ctx or _is_bool_expr(right):
                return right
        if isinstance(right, _Lit):
            if right.value:
                return _Lit(1)
            if bool_ctx or _is_bool_expr(left):
                return left
    return _Binary(node.op, left, right)


_PREC = {
    '||': 1,
    '&&': 2,
    '==': 3, '!=': 3, '<': 3, '<=': 3, '>': 3, '>=': 3,
}


def _format_expr(node: _Expr, parent_prec: int = 0) -> str:
    if isinstance(node, _Lit):
        return str(node.value)
    if isinstance(node, _Var):
        return node.name
    if isinstance(node, _Unary):
        text = f'{node.op}{_format_expr(node.operand, 4)}'
        return f'({text})' if parent_prec > 4 else text
    prec = _PREC[node.op]
    child_prec = prec if node.op not in ('&&', '||') else prec + 1
    left = _format_expr(node.left, child_prec)
    right = _format_expr(node.right, child_prec)
    text = f'{left} {node.op} {right}'
    if prec < parent_prec:
        return f'({text})'
    return text


def _part_visual_signature(
    section: _Section, owners: tuple[str, ...]
) -> tuple[str, str, str, str, tuple[tuple[str, str], ...], tuple[str, ...]]:
    mesh = _kv(section, 'mesh')
    material = _kv(section, 'material')
    target = _kv(section, 'target')
    material_slot = _kv(section, 'material_slot')
    extra = []
    for line in section.lines:
        stripped = line.strip()
        if not stripped:
            continue
        key, _sep, value = stripped.partition('=')
        key = key.strip()
        if key not in ('mesh', 'material', 'target', 'material_slot', 'visible'):
            extra.append((key, value.strip()))
    return (mesh, material, target, material_slot, tuple(sorted(extra)), owners)


def _remove_kv(section: _Section, key: str) -> None:
    prefix = f'{key}='
    section.lines = [line for line in section.lines if not line.strip().startswith(prefix)]


def _parse_int(text: str) -> int | None:
    try:
        return int(text.strip())
    except (ValueError, AttributeError):
        return None


@dataclass
class _PartInfo:
    section: _Section
    sig: tuple[str, str, str, str, tuple[tuple[str, str], ...], tuple[str, ...]]
    ast: _Expr | None
    vars: frozenset[str]
    removed: bool = False


def prune_noop_switches(package: Path | str) -> dict[str, object]:
    """Remove provably dead/no-op ``$switch_*`` parameters from ``mod.ini``.

    A switch variable ``V`` with domain ``D`` is a no-op if, for every
    assignment to the other variables appearing alongside ``V`` in Part
    ``visible=`` expressions, every value ``v in D`` enables the exact same set
    of Part visual signatures ``(mesh, material, target, material_slot, extra)``.

    Any variable referenced by ``[Rule*]``, ``[Binding*]``, any non-Part/Key/
    Parameter/UI section, or any unparseable ``visible=`` expression is skipped
    conservatively.
    """
    root = Path(package)
    ini_path = _package_ini(root)
    if ini_path is None:
        return {'pruned_switches': [], 'removed_parts': 0}

    header, sections, crlf = _read_ini(ini_path)

    # 1. Collect parameter metadata, key domains/labels, and protected variables.
    param_defaults: dict[str, int] = {}
    param_ranges: dict[str, tuple[int, ...]] = {}
    param_sections: dict[str, list[_Section]] = {}
    key_domains: dict[str, tuple[int, ...]] = {}
    key_labels: dict[str, str] = {}
    protected_vars: set[str] = set()
    part_owners: dict[str, set[str]] = {}

    for section in sections:
        name = section.name
        if name.startswith('Parameter'):
            var = _kv(section, 'variable')
            if var.startswith('$switch_'):
                ptype = _kv(section, 'type').lower()
                if ptype and ptype != 'int':
                    protected_vars.add(var)
                    continue
                default_raw = _kv(section, 'default')
                default_val = _parse_int(default_raw) if default_raw else 0
                if default_val is None:
                    protected_vars.add(var)
                    continue
                param_defaults[var] = default_val
                param_sections.setdefault(var, []).append(section)
                min_val = _parse_int(_kv(section, 'min'))
                max_val = _parse_int(_kv(section, 'max'))
                if min_val is not None and max_val is not None and min_val <= max_val:
                    param_ranges[var] = tuple(range(min_val, max_val + 1))
            # Any variable referenced by non-identity Parameter lines is protected.
            for line in section.lines:
                stripped = line.strip()
                if not stripped or stripped.startswith('variable='):
                    continue
                protected_vars.update(_VAR_TOKEN_RE.findall(stripped))
        elif name.startswith('Key'):
            label = _kv(section, 'label')
            for line in section.lines:
                stripped = line.strip()
                match = _KEY_DOMAIN_RE.fullmatch(stripped)
                if not match:
                    if stripped.startswith('$switch_') and '=' in stripped:
                        protected_vars.update(_VAR_TOKEN_RE.findall(stripped))
                    continue
                var = match.group(1)
                vals: list[int] = []
                for item in match.group(2).split(','):
                    parsed = _parse_int(item)
                    if parsed is not None and parsed not in vals:
                        vals.append(parsed)
                if vals:
                    key_domains[var] = tuple(vals)
                if label and var not in key_labels:
                    key_labels[var] = label
        elif name.startswith('UI'):
            continue
        elif name.startswith('Part'):
            continue
        else:
            # Rule*, Binding*, Material*, Mesh*, Replace*, etc.: protect any
            # referenced $var conservatively.
            for line in section.lines:
                stripped = line.strip()
                if not stripped:
                    continue
                if name.startswith('Replace') and stripped.startswith('parts='):
                    for part_name in stripped[6:].split(','):
                        part_name = part_name.strip()
                        if part_name:
                            part_owners.setdefault(part_name, set()).add(name)
                else:
                    protected_vars.update(_VAR_TOKEN_RE.findall(stripped))

    # Build unified domain and default maps for candidate $switch_* variables.
    domains: dict[str, tuple[int, ...]] = {}
    defaults: dict[str, int] = {}
    for var in sorted(set(param_defaults) | set(key_domains)):
        if var in protected_vars:
            continue
        domain = key_domains.get(var) or param_ranges.get(var)
        if domain is None or len(domain) < 2:
            continue
        default_val = param_defaults.get(var, domain[0])
        domains[var] = domain
        defaults[var] = default_val

    if not domains:
        return {'pruned_switches': [], 'removed_parts': 0}

    # 2. Collect Part info and parse visible= expressions.
    parts: list[_PartInfo] = []
    for section in sections:
        if not section.name.startswith('Part'):
            continue
        vis_raw = _kv(section, 'visible')
        owners = tuple(sorted(part_owners.get(section.name, ())))
        sig = _part_visual_signature(section, owners)
        if not vis_raw:
            parts.append(_PartInfo(section=section, sig=sig, ast=_Lit(1), vars=frozenset()))
            continue
        try:
            ast = _parse_visible(vis_raw)
        except _VisParseError:
            protected_vars.update(_VAR_TOKEN_RE.findall(vis_raw))
            parts.append(_PartInfo(section=section, sig=sig, ast=None, vars=frozenset()))
            continue
        parts.append(_PartInfo(section=section, sig=sig, ast=ast, vars=_collect_vars(ast)))

    # Remove any variable tainted by an unparseable visible= expression.
    for var in list(domains):
        if var in protected_vars:
            del domains[var]
            defaults.pop(var, None)

    if not domains:
        return {'pruned_switches': [], 'removed_parts': 0}

    # 3. Fixed-point pruning loop.
    pruned_vars: set[str] = set()
    pruned_list: list[dict[str, str]] = []
    removed_part_names: set[str] = set()

    def _var_domain_for_env(var_name: str) -> tuple[int, ...]:
        if var_name in key_domains:
            return key_domains[var_name]
        if var_name in param_ranges:
            return param_ranges[var_name]
        return (0, 1)

    changed = True
    while changed:
        changed = False
        for var in sorted(list(domains)):
            if var in pruned_vars or var in protected_vars:
                continue
            domain = domains[var]
            default_val = defaults[var]
            check_domain = domain if default_val in domain else (default_val, *domain)
            affected = [p for p in parts if not p.removed and var in p.vars and p.ast is not None]
            if affected:
                others = sorted({v for p in affected for v in p.vars if v != var})
                if len(others) > _MAX_OTHER_VARS:
                    continue
                other_domains = [_var_domain_for_env(v) for v in others]
                if math.prod(len(d) for d in other_domains) > _MAX_ENV_COMBINATIONS:
                    continue
                is_noop = True
                for combo in itertools.product(*other_domains):
                    env: dict[str, int | float] = dict(zip(others, combo))
                    env[var] = check_domain[0]
                    baseline = frozenset(p.sig for p in affected if _eval_expr(p.ast, env))
                    for candidate_val in check_domain[1:]:
                        env[var] = candidate_val
                        cur = frozenset(p.sig for p in affected if _eval_expr(p.ast, env))
                        if cur != baseline:
                            is_noop = False
                            break
                    if not is_noop:
                        break
                if not is_noop:
                    continue

            # Provable no-op switch: substitute var = default_val and simplify.
            sub_val = default_val if default_val in domain else domain[0]
            for part in affected:
                assert part.ast is not None
                simplified = _simplify_expr(part.ast, var, sub_val, bool_ctx=True)
                if isinstance(simplified, _Lit):
                    if not simplified.value:
                        part.removed = True
                        removed_part_names.add(part.section.name)
                    else:
                        _remove_kv(part.section, 'visible')
                        part.ast = _Lit(1)
                        part.vars = frozenset()
                else:
                    _set_kv(part.section, 'visible', _format_expr(simplified))
                    part.ast = simplified
                    part.vars = _collect_vars(simplified)

            pruned_vars.add(var)
            del domains[var]
            pruned_list.append({'variable': var, 'label': key_labels.get(var, '')})
            changed = True

    if not pruned_vars:
        return {'pruned_switches': [], 'removed_parts': 0}

    # 4. Drop dead Parameter*, Key*, UI*, and constant-0 Part* sections.
    removed_section_objs: set[int] = set()
    for var in pruned_vars:
        for sec in param_sections.get(var, ()):
            removed_section_objs.add(id(sec))
    for part in parts:
        if part.removed:
            removed_section_objs.add(id(part.section))

    removed_ui_names: set[str] = set()
    for section in sections:
        if section.name.startswith('Key'):
            kept_lines: list[str] = []
            removed_any = False
            has_other_var = False
            for line in section.lines:
                match = _KEY_ANY_VAR_RE.fullmatch(line.strip())
                if match:
                    if match.group(1) in pruned_vars:
                        removed_any = True
                        continue
                    has_other_var = True
                kept_lines.append(line)
            if removed_any:
                if has_other_var:
                    section.lines = kept_lines
                else:
                    removed_section_objs.add(id(section))
        elif section.name.startswith('UI'):
            if any(
                token in pruned_vars
                for line in section.lines
                for token in _VAR_TOKEN_RE.findall(line)
            ):
                removed_section_objs.add(id(section))
                removed_ui_names.add(section.name)

    remaining = [section for section in sections if id(section) not in removed_section_objs]

    # Clean up parts= lists and UI children= lists.
    for section in remaining:
        if removed_part_names:
            raw_parts = _kv(section, 'parts')
            if raw_parts:
                names = [item.strip() for item in raw_parts.split(',') if item.strip()]
                if any(name in removed_part_names for name in names):
                    _set_kv(
                        section,
                        'parts',
                        ','.join(name for name in names if name not in removed_part_names),
                    )
        if removed_ui_names and section.name.startswith('UI'):
            raw_children = _kv(section, 'children')
            if raw_children:
                names = [item.strip() for item in raw_children.split(',') if item.strip()]
                if any(name in removed_ui_names for name in names):
                    _set_kv(
                        section,
                        'children',
                        ','.join(name for name in names if name not in removed_ui_names),
                    )

    _write_ini(ini_path, header, remaining, crlf)

    removed_parts_count = len(removed_part_names)
    dedupe_after = dedupe_part_sections(package)
    if dedupe_after:
        removed_parts_count += int(dedupe_after[0].get('removed_parts', 0))

    return {
        'pruned_switches': pruned_list,
        'removed_parts': removed_parts_count,
    }


def dedupe_resource_package(package: Path | str) -> dict[str, object]:
    """Run every resource-sharing pass against one exported package."""
    meshes = dedupe_mesh_resources(package)
    materials = dedupe_material_resources(package)
    parts = dedupe_part_sections(package)
    switches = prune_noop_switches(package)
    return {
        'meshes': meshes[0] if meshes else {},
        'materials': materials[0] if materials else {},
        'parts': parts[0] if parts else {},
        'switches': switches,
    }
