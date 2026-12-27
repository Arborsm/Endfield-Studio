"""Verify ABI/signature compatibility between Studio's Blender export patches and EFF_Blender.

Pure-AST checker (requires neither Blender nor ``bpy``) that catches monkey-patch
signature drift like #18 (``_official_material_slot`` missing upstream's new
``matched_slot`` parameter) before a release is ever published.

Usage:
    python scripts/check_eff_addon_contract.py                    # Offline check vs submodule + rev parity
    python scripts/check_eff_addon_contract.py --addon-dir PATH   # Check against an extracted EFF_Blender dir
    python scripts/check_eff_addon_contract.py --verify-pinned-zip # Download pinned zip, verify SHA256 & check
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import inspect
from pathlib import Path
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from studio.deps.constants import (  # noqa: E402
    EFF_ADDON_CONTINUOUS_URL,
    EFF_ADDON_REVISION,
    EFF_ADDON_SHA256,
    EFF_ADDON_URL,
)
from studio.version import APP_VERSION, PACKAGE_NAME  # noqa: E402

_SENTINEL = object()


def signature_from_ast_func(fn: ast.FunctionDef) -> inspect.Signature:
    """Build an ``inspect.Signature`` from an ``ast.FunctionDef`` node."""
    args = fn.args
    params: list[inspect.Parameter] = []

    pos_all = list(args.posonlyargs) + list(args.args)
    num_pos_defaults = len(args.defaults)
    first_default_idx = len(pos_all) - num_pos_defaults

    for idx, arg in enumerate(pos_all):
        kind = (
            inspect.Parameter.POSITIONAL_ONLY
            if idx < len(args.posonlyargs)
            else inspect.Parameter.POSITIONAL_OR_KEYWORD
        )
        default = _SENTINEL if idx >= first_default_idx else inspect.Parameter.empty
        params.append(inspect.Parameter(arg.arg, kind, default=default))

    if args.vararg is not None:
        params.append(
            inspect.Parameter(args.vararg.arg, inspect.Parameter.VAR_POSITIONAL)
        )

    for arg, kw_default in zip(args.kwonlyargs, args.kw_defaults):
        default = _SENTINEL if kw_default is not None else inspect.Parameter.empty
        params.append(
            inspect.Parameter(arg.arg, inspect.Parameter.KEYWORD_ONLY, default=default)
        )

    if args.kwarg is not None:
        params.append(
            inspect.Parameter(args.kwarg.arg, inspect.Parameter.VAR_KEYWORD)
        )

    return inspect.Signature(params)


def find_function_def(tree: ast.AST, name: str, *, top_level_only: bool = False) -> ast.FunctionDef | None:
    """Locate a function definition by name in an AST."""
    if top_level_only and isinstance(tree, ast.Module):
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return node
        return None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def find_call_sites(tree: ast.AST, func_name: str) -> list[tuple[int, int, list[str], bool, bool]]:
    """Return ``(lineno, pos_count, kw_names, has_star, has_dstar)`` for calls to ``func_name``."""
    sites: list[tuple[int, int, list[str], bool, bool]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = node.func
        matched = (
            (isinstance(callee, ast.Name) and callee.id == func_name)
            or (isinstance(callee, ast.Attribute) and callee.attr == func_name)
        )
        if not matched:
            continue
        pos_count = 0
        has_star = False
        for a in node.args:
            if isinstance(a, ast.Starred):
                has_star = True
            else:
                pos_count += 1
        kw_names: list[str] = []
        has_dstar = False
        for kw in node.keywords:
            if kw.arg is None:
                has_dstar = True
            else:
                kw_names.append(kw.arg)
        sites.append((getattr(node, 'lineno', 0), pos_count, kw_names, has_star, has_dstar))
    return sites


def _bind_error(sig: inspect.Signature, pos_count: int, kw_names: list[str]) -> str | None:
    try:
        sig.bind(*([_SENTINEL] * pos_count), **{k: _SENTINEL for k in kw_names})
    except TypeError as exc:
        return str(exc)
    return None


def _check_patch_compat(
    label: str,
    upstream_sig: inspect.Signature,
    patch_sig: inspect.Signature,
    call_sites: list[tuple[int, int, list[str], bool, bool]],
    source_file: str,
) -> list[str]:
    errors: list[str] = []

    # 1. Patch must accept every parameter declared on the upstream function
    #    (both when all optional positional params are passed positionally, and
    #    when kwonly params are passed by keyword).
    pos_params = [
        p for p in upstream_sig.parameters.values()
        if p.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        )
    ]
    kw_only_names = [
        p.name for p in upstream_sig.parameters.values()
        if p.kind is inspect.Parameter.KEYWORD_ONLY
    ]
    err = _bind_error(patch_sig, len(pos_params), kw_only_names)
    if err:
        errors.append(
            f'{label}: patch signature {patch_sig} cannot accept full upstream signature '
            f'{upstream_sig} ({err})'
        )

    # Also test keyword-passing for positional-or-keyword parameters when upstream has them.
    pos_or_kw = [
        p.name for p in upstream_sig.parameters.values()
        if p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD
    ]
    pos_only_count = sum(
        1 for p in upstream_sig.parameters.values()
        if p.kind is inspect.Parameter.POSITIONAL_ONLY
    )
    if pos_or_kw:
        err_kw = _bind_error(patch_sig, pos_only_count, pos_or_kw + kw_only_names)
        if err_kw:
            errors.append(
                f'{label}: patch signature {patch_sig} cannot accept upstream keyword call '
                f'for {upstream_sig} ({err_kw})'
            )

    # 2. Patch must accept every concrete call site in upstream code.
    for lineno, pos_count, kw_names, has_star, has_dstar in call_sites:
        if has_star or has_dstar:
            continue
        err_site = _bind_error(patch_sig, pos_count, kw_names)
        if err_site:
            errors.append(
                f'{label}: patch signature {patch_sig} fails upstream call site '
                f'{source_file}:{lineno} ({pos_count} pos, kw={kw_names}): {err_site}'
            )

    return errors


def check_addon_dir(addon_dir: Path, repo_root: Path = ROOT) -> list[str]:
    """Verify all Studio monkey-patches and direct calls against an ``EFF_Blender`` directory."""
    errors: list[str] = []
    native_py = addon_dir / 'eiem_native_export.py'
    addon_py = addon_dir / 'eiem_blender_addon.py'
    entry_py = repo_root / 'studio' / 'pipeline' / 'blender' / 'export' / 'entry.py'
    res_ids_py = repo_root / 'studio' / 'pipeline' / 'blender' / 'export' / 'resource_ids.py'

    for req in (native_py, addon_py, entry_py, res_ids_py):
        if not req.is_file():
            errors.append(f'Required source file missing: {req}')
    if errors:
        return errors

    native_tree = ast.parse(native_py.read_text(encoding='utf-8-sig'), filename=str(native_py))
    addon_tree = ast.parse(addon_py.read_text(encoding='utf-8-sig'), filename=str(addon_py))
    entry_tree = ast.parse(entry_py.read_text(encoding='utf-8-sig'), filename=str(entry_py))
    res_ids_tree = ast.parse(res_ids_py.read_text(encoding='utf-8-sig'), filename=str(res_ids_py))

    # 1. native_export.inherited_source_material_slot <-> entry._official_material_slot
    up_slot = find_function_def(native_tree, 'inherited_source_material_slot', top_level_only=True)
    my_slot = find_function_def(entry_tree, '_official_material_slot', top_level_only=True)
    if up_slot is None:
        errors.append('Upstream eiem_native_export.py missing inherited_source_material_slot')
    elif my_slot is None:
        errors.append('entry.py missing _official_material_slot')
    else:
        errors.extend(
            _check_patch_compat(
                'inherited_source_material_slot',
                signature_from_ast_func(up_slot),
                signature_from_ast_func(my_slot),
                find_call_sites(native_tree, 'inherited_source_material_slot'),
                'eiem_native_export.py',
            )
        )

    # 2. native_export.collect_material <-> resource_ids.least_texture_template_patch.collect
    up_collect = find_function_def(native_tree, 'collect_material', top_level_only=True)
    my_collect = find_function_def(res_ids_tree, 'collect')
    if up_collect is None:
        errors.append('Upstream eiem_native_export.py missing collect_material')
    elif my_collect is None:
        errors.append('resource_ids.py missing collect wrapper')
    else:
        up_sig = signature_from_ast_func(up_collect)
        my_sig = signature_from_ast_func(my_collect)
        first5 = list(up_sig.parameters.keys())[:5]
        if first5 != ['addon', 'source', 'mat', 'images', 'textures']:
            errors.append(
                f'collect_material: first 5 positional params changed to {first5!r}, '
                f"expected ['addon', 'source', 'mat', 'images', 'textures']"
            )
        errors.extend(
            _check_patch_compat(
                'collect_material',
                up_sig,
                my_sig,
                find_call_sites(native_tree, 'collect_material'),
                'eiem_native_export.py',
            )
        )

    # 3. addon.shared_bone_source_candidates <-> entry.scoped_shared_candidates
    up_shared = find_function_def(addon_tree, 'shared_bone_source_candidates', top_level_only=True)
    my_shared = find_function_def(entry_tree, 'scoped_shared_candidates')
    if up_shared is None:
        errors.append('Upstream eiem_blender_addon.py missing shared_bone_source_candidates')
    elif my_shared is None:
        errors.append('entry.py missing scoped_shared_candidates')
    else:
        errors.extend(
            _check_patch_compat(
                'shared_bone_source_candidates',
                signature_from_ast_func(up_shared),
                signature_from_ast_func(my_shared),
                find_call_sites(addon_tree, 'shared_bone_source_candidates')
                + find_call_sites(native_tree, 'shared_bone_source_candidates'),
                'eiem_blender_addon.py',
            )
        )

    # 4. addon.export_skin_binding <-> entry.scoped_export_skin_binding
    up_skin = find_function_def(addon_tree, 'export_skin_binding', top_level_only=True)
    my_skin = find_function_def(entry_tree, 'scoped_export_skin_binding')
    if up_skin is None:
        errors.append('Upstream eiem_blender_addon.py missing export_skin_binding')
    elif my_skin is None:
        errors.append('entry.py missing scoped_export_skin_binding')
    else:
        errors.extend(
            _check_patch_compat(
                'export_skin_binding',
                signature_from_ast_func(up_skin),
                signature_from_ast_func(my_skin),
                find_call_sites(addon_tree, 'export_skin_binding')
                + find_call_sites(native_tree, 'export_skin_binding'),
                'eiem_blender_addon.py',
            )
        )

    # 5. addon.export_package <- entry.py call sites
    up_export = find_function_def(addon_tree, 'export_package', top_level_only=True)
    if up_export is None:
        errors.append('Upstream eiem_blender_addon.py missing export_package')
    else:
        up_export_sig = signature_from_ast_func(up_export)
        entry_calls = find_call_sites(entry_tree, 'export_package')
        if not entry_calls:
            errors.append('entry.py has no addon.export_package(...) call site')
        for lineno, pos_count, kw_names, has_star, has_dstar in entry_calls:
            if has_star or has_dstar:
                continue
            err = _bind_error(up_export_sig, pos_count, kw_names)
            if err:
                errors.append(
                    f'export_package: entry.py:{lineno} call ({pos_count} pos, kw={kw_names}) '
                    f'does not match upstream {up_export_sig}: {err}'
                )

    return errors


def check_submodule_revision(repo_root: Path = ROOT) -> list[str]:
    """Ensure ``reference/upstream/EFF-blender`` HEAD matches ``EFF_ADDON_REVISION``."""
    sub_dir = repo_root / 'reference' / 'upstream' / 'EFF-blender'
    if not sub_dir.is_dir() or not (sub_dir / 'eiem_native_export.py').is_file():
        return [f'Upstream EFF-blender submodule not checked out at {sub_dir}']
    try:
        cp = subprocess.run(
            ['git', '-C', str(sub_dir), 'rev-parse', 'HEAD'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )
    except OSError:
        return []
    if cp.returncode != 0:
        return []
    actual = cp.stdout.strip().lower()
    expected = EFF_ADDON_REVISION.strip().lower()
    if actual != expected:
        return [
            f'EFF_ADDON_REVISION drift: studio/deps/constants.py pins {expected[:12]} '
            f'but reference/upstream/EFF-blender is at {actual[:12]}. '
            f'Sync the submodule before releasing so local tests validate the pinned revision.'
        ]
    return []


def verify_pinned_zip(repo_root: Path = ROOT, timeout: float = 60.0) -> list[str]:
    """Download the exact pinned EFF_Blender zip, check SHA256, and run AST contract verification."""
    urls = [EFF_ADDON_URL]
    if EFF_ADDON_CONTINUOUS_URL not in urls:
        urls.append(EFF_ADDON_CONTINUOUS_URL)

    last_exc: Exception | None = None
    data = b''
    for url in urls:
        req = urllib.request.Request(
            url,
            headers={'User-Agent': f'{PACKAGE_NAME}/{APP_VERSION}'},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            if data:
                break
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            continue

    if not data:
        return [f'Failed to download pinned EFF_Blender archive ({urls[0]}): {last_exc}']

    actual_sha = hashlib.sha256(data).hexdigest().lower()
    if EFF_ADDON_SHA256 and actual_sha != EFF_ADDON_SHA256.strip().lower():
        return [
            f'Pinned EFF_Blender SHA256 mismatch: expected {EFF_ADDON_SHA256[:16]} '
            f'got {actual_sha[:16]}'
        ]

    with tempfile.TemporaryDirectory(prefix='eff-addon-contract-') as tmp:
        tmp_path = Path(tmp)
        zip_path = tmp_path / 'addon.zip'
        zip_path.write_bytes(data)
        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(tmp_path / 'extracted')
        extracted = tmp_path / 'extracted'
        candidates = list(extracted.rglob('eiem_native_export.py'))
        if not candidates:
            return ['Pinned EFF_Blender zip does not contain eiem_native_export.py']
        addon_dir = candidates[0].parent
        return check_addon_dir(addon_dir, repo_root=repo_root)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description='Verify Studio Blender export hooks against EFF_Blender signatures.',
    )
    parser.add_argument(
        '--addon-dir',
        type=Path,
        default=None,
        help='Check against a specific EFF_Blender directory instead of the submodule.',
    )
    parser.add_argument(
        '--verify-pinned-zip',
        action='store_true',
        help='Download EFF_ADDON_URL, verify EFF_ADDON_SHA256, and check the extracted archive.',
    )
    parser.add_argument(
        '--skip-rev-check',
        action='store_true',
        help='Skip comparing submodule HEAD against EFF_ADDON_REVISION.',
    )
    args = parser.parse_args(argv)

    errors: list[str] = []
    if args.verify_pinned_zip:
        errors.extend(verify_pinned_zip(ROOT))
    elif args.addon_dir is not None:
        errors.extend(check_addon_dir(args.addon_dir, ROOT))
    else:
        if not args.skip_rev_check:
            errors.extend(check_submodule_revision(ROOT))
        errors.extend(check_addon_dir(ROOT / 'reference' / 'upstream' / 'EFF-blender', ROOT))

    if errors:
        for err in errors:
            print(f'EFF_ADDON_CONTRACT_FAIL: {err}', file=sys.stderr)
        return 1

    mode = 'pinned-zip' if args.verify_pinned_zip else str(args.addon_dir or 'submodule')
    print(f'EFF_ADDON_CONTRACT_OK mode={mode} rev={EFF_ADDON_REVISION[:12]}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
