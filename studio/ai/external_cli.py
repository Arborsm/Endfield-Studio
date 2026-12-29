"""External local AI CLI runner (Claude Code / Codex / Gemini / OpenCode / Custom)
for EFMI -> EFF conversion diagnosis and validated Supplement v2 generation.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from typing import TYPE_CHECKING, Any
import uuid

from studio.ai.context import build_ai_context
from studio.core.procstream import clean_subprocess_env
from studio.pipeline.supplement import (
    SUPPLEMENT_SCHEMA_VERSION,
    validate_supplement,
)

# CLI discovery runs before a diagnosis and does not need the agent runtime.
if TYPE_CHECKING:
    from studio.ai.assistant import SupplementProposal

__all__ = [
    'EXTERNAL_CLI_PRESETS',
    'ExternalCliPreset',
    'build_cli_command',
    'build_external_cli_prompt',
    'clear_external_cli_sessions',
    'detect_external_clis',
    'diagnose_mod_external_cli',
    'parse_external_cli_proposal',
]

_MAX_SESSIONS = 16
_EXTERNAL_CLI_SESSIONS: OrderedDict[str, dict[str, Any]] = OrderedDict()


def clear_external_cli_sessions() -> None:
    """Clear cached in-memory external CLI diagnosis sessions."""
    _EXTERNAL_CLI_SESSIONS.clear()


def _store_session(session_id: str, payload: dict[str, Any]) -> None:
    _EXTERNAL_CLI_SESSIONS[session_id] = payload
    _EXTERNAL_CLI_SESSIONS.move_to_end(session_id)
    while len(_EXTERNAL_CLI_SESSIONS) > _MAX_SESSIONS:
        _EXTERNAL_CLI_SESSIONS.popitem(last=False)


@dataclass(frozen=True)
class ExternalCliPreset:
    id: str
    name: str
    binary: str
    supports_model: bool
    read_only_sandbox: bool
    args_summary: str
    hint: str


EXTERNAL_CLI_PRESETS: tuple[ExternalCliPreset, ...] = (
    ExternalCliPreset(
        id='claude',
        name='Claude Code',
        binary='claude',
        supports_model=True,
        read_only_sandbox=True,
        args_summary='claude -p --output-format text --tools Read,Glob,Grep',
        hint='使用本机 Claude Code 订阅额度，在只读模式下检查 Mod 目录并输出补充规则。',
    ),
    ExternalCliPreset(
        id='codex',
        name='Codex CLI',
        binary='codex',
        supports_model=True,
        read_only_sandbox=True,
        args_summary='codex exec --sandbox read-only --skip-git-repo-check -C <modDir>',
        hint='使用本机 OpenAI Codex CLI，在只读沙箱中分析 Mod 目录并输出补充规则。',
    ),
    ExternalCliPreset(
        id='gemini',
        name='Gemini CLI',
        binary='gemini',
        supports_model=True,
        read_only_sandbox=False,
        args_summary='gemini -p "" (stdin)',
        hint='使用本机 Gemini CLI 分析诊断上下文与 Mod INI 文件。',
    ),
    ExternalCliPreset(
        id='opencode',
        name='OpenCode',
        binary='opencode',
        supports_model=True,
        read_only_sandbox=False,
        args_summary='opencode run (stdin)',
        hint='使用本机 OpenCode CLI 分析并输出补充规则 JSON。',
    ),
    ExternalCliPreset(
        id='custom',
        name='Custom CLI',
        binary='',
        supports_model=False,
        read_only_sandbox=False,
        args_summary='自定义命令（支持 {prompt_file} / {output_file} / {mod_dir} / stdin）',
        hint='自定义外部命令模板；未含 {prompt_file} 时通过标准输入传入提示词，未含 {output_file} 时解析标准输出。',
    ),
)

_PRESETS_BY_ID: dict[str, ExternalCliPreset] = {p.id: p for p in EXTERNAL_CLI_PRESETS}


def _extra_search_dirs() -> list[Path]:
    home = Path.home()
    candidates: list[Path] = []
    if os.name == 'nt':
        appdata = os.environ.get('APPDATA')
        localappdata = os.environ.get('LOCALAPPDATA')
        if appdata:
            candidates.append(Path(appdata) / 'npm')
        if localappdata:
            candidates.append(Path(localappdata) / 'Programs')
            candidates.append(Path(localappdata) / 'Microsoft' / 'WinGet' / 'Links')
        candidates.append(home / '.local' / 'bin')
        candidates.append(home / '.cargo' / 'bin')
    else:
        candidates.extend([
            home / '.local' / 'bin',
            home / '.npm-global' / 'bin',
            home / '.cargo' / 'bin',
            Path('/usr/local/bin'),
        ])
        nvm_versions = home / '.nvm' / 'versions' / 'node'
        if nvm_versions.is_dir():
            for ver_dir in sorted(nvm_versions.iterdir(), reverse=True):
                bin_dir = ver_dir / 'bin'
                if bin_dir.is_dir():
                    candidates.append(bin_dir)
                    break
    return [d for d in candidates if d.is_dir()]


def _find_binary(binary: str) -> str:
    if not binary:
        return ''
    found = shutil.which(binary)
    if found:
        return found
    extra_dirs = _extra_search_dirs()
    if extra_dirs:
        joined = os.pathsep.join(str(d) for d in extra_dirs)
        found = shutil.which(binary, path=joined)
        if found:
            return found
    return ''


def detect_external_clis() -> list[dict[str, Any]]:
    """Probe installed external AI CLI binaries on this machine."""
    results: list[dict[str, Any]] = []
    for preset in EXTERNAL_CLI_PRESETS:
        if preset.id == 'custom':
            results.append({
                'id': preset.id,
                'name': preset.name,
                'binary': '',
                'detected': True,
                'path': '',
                'supportsModel': preset.supports_model,
                'readOnlySandbox': preset.read_only_sandbox,
                'argsSummary': preset.args_summary,
                'hint': preset.hint,
            })
            continue
        resolved = _find_binary(preset.binary)
        results.append({
            'id': preset.id,
            'name': preset.name,
            'binary': preset.binary,
            'detected': bool(resolved),
            'path': resolved,
            'supportsModel': preset.supports_model,
            'readOnlySandbox': preset.read_only_sandbox,
            'argsSummary': preset.args_summary,
            'hint': preset.hint,
        })
    return results


def _split_custom_command(template: str) -> list[str]:
    text = str(template or '').strip()
    if not text:
        raise ValueError('Custom CLI command template must not be empty')
    if os.name == 'nt':
        # Preserve Windows backslashes while respecting quoted arguments.
        parts = shlex.split(text, posix=False)
        cleaned: list[str] = []
        for token in parts:
            if len(token) >= 2 and token[0] == token[-1] and token[0] in ('"', "'"):
                cleaned.append(token[1:-1])
            else:
                cleaned.append(token)
        return cleaned
    return shlex.split(text, posix=True)


def build_cli_command(
    cli_id: str,
    *,
    binary_path: str = '',
    mod_dir: Path,
    prompt_file: Path,
    output_file: Path,
    model: str = '',
    custom_command: str = '',
    report_path: Path | None = None,
    official_package: Path | None = None,
) -> tuple[list[str], bool, bool]:
    """Return ``(argv, use_stdin, uses_output_file)`` for the selected external CLI."""
    cid = str(cli_id or '').strip().lower()
    if cid not in _PRESETS_BY_ID:
        raise ValueError(f'Unsupported external CLI preset: {cli_id!r}')

    clean_model = str(model or '').strip()

    if cid == 'custom':
        raw_tokens = _split_custom_command(custom_command)
        placeholders = {
            '{prompt_file}': str(prompt_file),
            '{output_file}': str(output_file),
            '{mod_dir}': str(mod_dir),
            '{report_path}': str(report_path) if report_path else '',
            '{official_package}': str(official_package) if official_package else '',
        }
        uses_prompt_file = False
        uses_output_file = False
        argv: list[str] = []
        for token in raw_tokens:
            if '{prompt_file}' in token:
                uses_prompt_file = True
            if '{output_file}' in token:
                uses_output_file = True
            rendered = token
            for key, val in placeholders.items():
                if key in rendered:
                    rendered = rendered.replace(key, val)
            argv.append(rendered)
        if not argv or not argv[0]:
            raise ValueError('Custom CLI command has no executable')
        return argv, (not uses_prompt_file), uses_output_file

    preset = _PRESETS_BY_ID[cid]
    exe = binary_path or _find_binary(preset.binary)
    if not exe:
        raise RuntimeError(
            f'External CLI "{preset.name}" ({preset.binary}) was not found on PATH.'
        )

    if cid == 'claude':
        argv = [
            exe,
            '-p',
            '--output-format',
            'text',
            '--no-session-persistence',
            '--tools',
            'Read,Glob,Grep',
            '--allowedTools',
            'Read,Glob,Grep',
        ]
        if report_path is not None and report_path.parent.is_dir():
            try:
                report_path.resolve().relative_to(mod_dir.resolve())
            except ValueError:
                argv.extend(['--add-dir', str(report_path.parent.resolve())])
        if clean_model:
            argv.extend(['--model', clean_model])
        return argv, True, False

    if cid == 'codex':
        argv = [
            exe,
            'exec',
            '--sandbox',
            'read-only',
            '--skip-git-repo-check',
            '--ephemeral',
            '-C',
            str(mod_dir),
            '-o',
            str(output_file),
        ]
        if clean_model:
            argv.extend(['-m', clean_model])
        argv.append('-')
        return argv, True, True

    if cid == 'gemini':
        argv = [exe]
        if clean_model:
            argv.extend(['-m', clean_model])
        argv.extend(['-p', ''])
        return argv, True, False

    if cid == 'opencode':
        argv = [exe, 'run']
        if clean_model:
            argv.extend(['--model', clean_model])
        return argv, True, False

    raise ValueError(f'Unhandled external CLI preset: {cid!r}')


def _compact_context_for_cli(context_bundle: dict[str, Any], max_chars: int = 36000) -> str:
    encoded = json.dumps(context_bundle, ensure_ascii=False, indent=2)
    if len(encoded) <= max_chars:
        return encoded
    slim = dict(context_bundle)
    # Trim verbose lists while preserving actionable_gaps, components, official meshes, and existing profile.
    if isinstance(slim.get('ini_files'), list) and len(slim['ini_files']) > 40:
        slim['ini_files'] = slim['ini_files'][:40]
    encoded = json.dumps(slim, ensure_ascii=False, indent=2)
    if len(encoded) <= max_chars:
        return encoded
    return encoded[:max_chars] + '\n... (truncated; inspect files directly in the working directory)'


def build_external_cli_prompt(
    mod_root: Path,
    context_bundle: dict[str, Any],
    *,
    report_path: Path | None = None,
    official_package: Path | None = None,
    user_note: str = '',
    followup_question: str = '',
    prior_turns: list[dict[str, Any]] | None = None,
    repair_feedback: dict[str, Any] | None = None,
    language: str = 'zh',
) -> str:
    """Build a self-contained diagnostic prompt for an external local AI CLI."""
    from studio.ai.assistant import _CONSTANT_RULES, SupplementProposal

    lang_hint = (
        'Simplified Chinese (简体中文)'
        if str(language).lower().startswith('zh')
        else 'English'
    )
    schema_json = json.dumps(
        SupplementProposal.model_json_schema(),
        ensure_ascii=False,
        indent=2,
    )
    ctx_json = _compact_context_for_cli(context_bundle)

    lines: list[str] = [
        'You are Endfield Studio\'s EFMI -> EFF Conversion Diagnostic Assistant running inside an external CLI.',
        f'Your working directory is the EFMI mod folder: {mod_root}',
        'DO NOT modify any files on disk. Only read INI/report files as needed and output a single validated JSON object.',
        '',
        '## Hard Rules',
        'For actionable_gaps.buffer_layouts with state=candidate, use supplement.parse.component_patches[cid].buffer_layout_id only with a verified candidates[].id supported by INI and stream evidence. If ambiguous, explain and omit the patch. Never guess offsets or hide failed draws. Handled layouts need no patch.',
        '1. Inspect the deterministic conversion context below first. Read INI files in the current working directory to verify branch conditions, CommandLists, toggle variables, or drifted hashes instead of guessing.',
        '2. For missed CommandLists with nested if/elif/else branches, prefer `supplement.parse.extra_entry_runs` so the native BranchTracker replays the full tree.',
        '3. For IB drift use official_catalog.lod0_meshes. For index_count_collisions prefer unique_ib_match across LODs. Check filtered_lod_components, not names. CrossIB component/source_index selects geometry; material_component owns the shader. Check cross_ib_materials and alpha_visibility before editing: vs alone is a pass guard, not evidence of a hidden Part.',
        '4. CRITICAL: `skipped_unmodified_targets` is a benign optimization (the game still renders vanilla). NEVER add `keep_unmodified_targets` unless the mod actually modified that part or you are overriding its material/textures. If no real defect exists, return `"supplement": {}`.',
        _CONSTANT_RULES,
        '5. NEVER invent resource names, INI section names, or official mesh names. NEVER emit disallowed EFFMAT keys in `material_props` (only `float.*`, `int.*`, `value4.*`, `color.*`, `texture_scale.*`, `texture_offset.*`, `keyword.*`, `remove.*`, `tag.*`, `texture.*`, `render_queue`).',
        '6. When gating a replaced component\'s draws on a switch so vanilla geometry should render when the toggle is off, also set `supplement.parse.component_patches[cid].vanilla_fallback_conditions` (e.g. `["!($var == 1)"]`). Prefer canonical variable names from `key_swaps`. Note that `meta_control_switches` (menu batch buttons that only mutate other switches) do not drive draws.',
        '7. Preserve still-valid rules from `existing_profile.supplement` when diagnosing incremental symptoms unless superseded.',
        f'8. Write `summary`, `findings`, and `reason` fields in {lang_hint}.',
        '',
        '## Paths',
        f'- Mod directory (CWD): {mod_root}',
    ]
    if official_package is not None:
        lines.append(f'- Official EFF source: {official_package}')
    if report_path is not None:
        lines.append(f'- Latest conversion report JSON: {report_path}')

    if user_note.strip():
        lines.extend(['', '## User Observed Symptom / Note', user_note.strip()])

    if prior_turns:
        lines.extend(['', '## Previous Diagnosis Turns'])
        for idx, turn in enumerate(prior_turns[-4:], start=1):
            lines.append(f'### Turn {idx}')
            if turn.get('question'):
                lines.append(f'User follow-up: {turn["question"]}')
            lines.append(f'Summary: {turn.get("summary", "")}')
            lines.append('Supplement JSON:')
            lines.append(json.dumps(turn.get('supplement') or {}, ensure_ascii=False, indent=2))

    if followup_question.strip():
        lines.extend([
            '',
            '## Current User Follow-up Question',
            followup_question.strip(),
            'Answer the follow-up clearly in `summary`/`findings` and return the complete updated `supplement`.',
        ])

    if repair_feedback:
        lines.extend([
            '',
            '## Deterministic Validation & Simulation Feedback (Self-Review Pass)',
            'Your previous proposal triggered validation errors or high-severity semantic warnings during DrawPlan simulation. '
            'Inspect your previous JSON and the deterministic simulation diff below, fix every error/defect '
            '(e.g. add `parse.component_patches[cid].vanilla_fallback_conditions` when a replaced part would disappear in default state), '
            'or confirm with explanation if the behavior is strictly intentional:',
            '```json',
            json.dumps(repair_feedback, ensure_ascii=False, indent=2),
            '```',
        ])

    lines.extend([
        '',
        '## Deterministic Conversion Context (5-Ledger Gaps & Parsed Summary)',
        '```json',
        ctx_json,
        '```',
        '',
        '## Required Output Format',
        'Return ONLY one valid JSON object matching this exact `SupplementProposal` JSON Schema (wrap it in a ```json ... ``` fence or output raw JSON with no trailing commentary after the JSON block):',
        '```json',
        schema_json,
        '```',
    ])
    return '\n'.join(lines) + '\n'


_FENCED_JSON_RE = re.compile(r'```(?:json)?\s*(\{.*?\})\s*```', re.IGNORECASE | re.DOTALL)


def _iter_json_candidates(raw_text: str) -> list[str]:
    text = str(raw_text or '').strip()
    if not text:
        return []
    candidates: list[str] = []
    if text.startswith('{') and text.endswith('}'):
        candidates.append(text)
    fenced = _FENCED_JSON_RE.findall(text)
    if fenced:
        candidates.extend(reversed(fenced))

    # Balanced brace scan from the last closing brace backward as fallback.
    decoder = json.JSONDecoder()
    starts = [m.start() for m in re.finditer(r'\{', text)]
    for pos in reversed(starts[-24:]):
        try:
            obj, end = decoder.raw_decode(text, pos)
            if isinstance(obj, dict):
                snippet = text[pos:end]
                if snippet not in candidates:
                    candidates.append(snippet)
        except ValueError:
            continue
    return candidates


def parse_external_cli_proposal(raw_text: str) -> SupplementProposal:
    """Extract and validate a ``SupplementProposal`` from raw external CLI text."""
    from studio.ai.assistant import SupplementProposal, SupplementSpec

    last_error: Exception | None = None
    for candidate in _iter_json_candidates(raw_text):
        try:
            data = json.loads(candidate)
        except ValueError as exc:
            last_error = exc
            continue
        if not isinstance(data, dict):
            continue
        # Handle both full SupplementProposal and bare SupplementSpec outputs.
        if 'summary' in data or 'supplement' in data or 'findings' in data:
            try:
                return SupplementProposal.model_validate(data)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                continue
        if any(k in data for k in ('parse', 'slot_map', 'material_decisions', 'export')):
            try:
                spec = SupplementSpec.model_validate(data)
                return SupplementProposal(
                    summary='External CLI generated supplement rules.',
                    findings=[],
                    supplement=spec,
                )
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                continue

    preview = str(raw_text or '').strip()
    if len(preview) > 400:
        preview = preview[-400:]
    detail = f' ({last_error})' if last_error is not None else ''
    raise RuntimeError(
        f'External CLI output did not contain a valid SupplementProposal JSON{detail}. '
        f'Tail: {preview or "(empty output)"}'
    )


def diagnose_mod_external_cli(
    mod_root: Path | str,
    cli_id: str,
    *,
    model: str = '',
    custom_command: str = '',
    timeout_sec: int = 300,
    character: str | None = None,
    official_package: Path | str | None = None,
    report_path: Path | str | None = None,
    slot_map_path: Path | str | None = None,
    user_note: str = '',
    session_id: str = '',
    followup_question: str = '',
    language: str = 'zh',
    max_repair_rounds: int = 1,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_stream: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Invoke a local external AI CLI and return a validated diagnosis result."""
    from studio.ai.assistant import _strip_empty

    mod_path = Path(mod_root).resolve()
    trace: list[dict[str, Any]] = []

    def emit(kind: str, message: str, detail: dict[str, Any] | None = None) -> None:
        entry: dict[str, Any] = {'kind': kind, 'message': message}
        if detail:
            entry['detail'] = detail
        trace.append(entry)
        if on_event is not None:
            on_event(entry)
        if cancel_check is not None and cancel_check():
            raise RuntimeError('AI diagnosis cancelled by user')

    sid = str(session_id or '').strip()
    followup = str(followup_question or '').strip()
    cached = _EXTERNAL_CLI_SESSIONS.get(sid) if (sid and followup) else None
    prior_turns: list[dict[str, Any]] = []
    turn_count = 1
    if cached is not None and cached.get('mod_root') == str(mod_path):
        prior_turns = list(cached.get('turns') or ())
        turn_count = int(cached.get('turnCount', 1)) + 1
        context_bundle = cached.get('context_bundle') or build_ai_context(
            mod_path,
            character=character,
            official_package=official_package,
            report_path=report_path,
            slot_map_path=slot_map_path,
        )
        emit('context', f'Continuing external CLI session {sid} (turn #{turn_count})')
    else:
        sid = uuid.uuid4().hex[:12]
        emit('context', 'Collecting 5-ledger conversion gaps and mod context')
        context_bundle = build_ai_context(
            mod_path,
            character=character,
            official_package=official_package,
            report_path=report_path,
            slot_map_path=slot_map_path,
        )

    pkg_dir = Path(context_bundle['official_package']) if context_bundle.get('official_package') else None
    rep_path = Path(report_path).resolve() if report_path and Path(report_path).is_file() else None
    prompt_text = build_external_cli_prompt(
        mod_path,
        context_bundle,
        report_path=rep_path,
        official_package=pkg_dir,
        user_note=user_note,
        followup_question=followup,
        prior_turns=prior_turns,
        language=language,
    )

    started_at = time.monotonic()
    deadline = started_at + max(15, int(timeout_sec or 300))
    all_thinking_parts: list[str] = []
    last_exit_code = 0
    last_binary = ''
    repair_rounds_run = 0
    repair_feedback: dict[str, Any] | None = None
    proposal: SupplementProposal | None = None
    supplement_dict: dict[str, Any] = {}
    validation: dict[str, Any] = {}

    def _run_once(prompt_str: str, pass_label: str) -> tuple[SupplementProposal, int, str, str]:
        stdout_chunks: list[str] = []
        stderr_chunks: list[str] = []
        with tempfile.TemporaryDirectory(prefix='efmi-ext-cli-') as tmp_dir:
            tmp = Path(tmp_dir)
            prompt_file = tmp / 'prompt.md'
            output_file = tmp / 'last_message.txt'
            prompt_file.write_text(prompt_str, encoding='utf-8')

            argv, use_stdin, uses_output_file = build_cli_command(
                cli_id,
                mod_dir=mod_path,
                prompt_file=prompt_file,
                output_file=output_file,
                model=model,
                custom_command=custom_command,
                report_path=rep_path,
                official_package=pkg_dir,
            )
            emit(
                'llm',
                f'Launching external CLI ({cli_id}{pass_label}): {Path(argv[0]).name}'
                + (f' [model={model}]' if model else ''),
                {'argv': argv[:8]},
            )

            creation_flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
            proc = subprocess.Popen(
                argv,
                cwd=str(mod_path),
                stdin=subprocess.PIPE if use_stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding='utf-8',
                errors='replace',
                env=clean_subprocess_env(),
                creationflags=creation_flags,
            )

            def _pump(stream: Any, sink: list[str], stream_kind: str) -> None:
                if stream is None:
                    return
                try:
                    for line in iter(stream.readline, ''):
                        sink.append(line)
                        if on_stream is not None and line:
                            on_stream({'kind': stream_kind, 'delta': line})
                finally:
                    try:
                        stream.close()
                    except OSError:
                        pass

            t_out = threading.Thread(
                target=_pump,
                args=(proc.stdout, stdout_chunks, 'thinking'),
                daemon=True,
            )
            t_err = threading.Thread(
                target=_pump,
                args=(proc.stderr, stderr_chunks, 'thinking'),
                daemon=True,
            )
            t_out.start()
            t_err.start()

            if use_stdin and proc.stdin is not None:
                try:
                    proc.stdin.write(prompt_str)
                    proc.stdin.close()
                except OSError:
                    pass

            cancelled = False
            timed_out = False
            while proc.poll() is None:
                if cancel_check is not None and cancel_check():
                    cancelled = True
                    proc.terminate()
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    proc.terminate()
                    break
                time.sleep(0.15)

            if cancelled or timed_out:
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2.0)

            t_out.join(timeout=3.0)
            t_err.join(timeout=3.0)

            if cancelled:
                raise RuntimeError('AI diagnosis cancelled by user')
            if timed_out:
                raise RuntimeError(f'External CLI ({cli_id}) timed out after {int(timeout_sec)}s')

            exit_code = int(proc.returncode or 0)
            stdout_text = ''.join(stdout_chunks)
            stderr_text = ''.join(stderr_chunks)
            file_output = (
                output_file.read_text(encoding='utf-8', errors='replace')
                if uses_output_file and output_file.is_file()
                else ''
            )

            if exit_code != 0 and not file_output.strip() and not stdout_text.strip():
                err_tail = (stderr_text or stdout_text).strip()[-400:]
                raise RuntimeError(
                    f'External CLI ({cli_id}) exited with code {exit_code}: {err_tail or "(no output)"}'
                )

            raw_response = file_output.strip() or stdout_text.strip()
            if exit_code != 0:
                emit('warning', f'External CLI exited with non-zero code {exit_code}; attempting to parse response')
            emit('validate', 'Parsing and deterministically validating supplement proposal')
            parsed_proposal = parse_external_cli_proposal(raw_response)
            thinking_part = '\n'.join(
                part
                for part in (stderr_text.strip(), stdout_text.strip() if file_output.strip() else '')
                if part
            ).strip()
            return parsed_proposal, exit_code, Path(argv[0]).name, thinking_part

    total_passes = 1 + max(0, int(max_repair_rounds or 0))
    for attempt in range(total_passes):
        current_prompt = (
            prompt_text
            if attempt == 0
            else build_external_cli_prompt(
                mod_path,
                context_bundle,
                report_path=rep_path,
                official_package=pkg_dir,
                user_note=user_note,
                followup_question=followup,
                prior_turns=prior_turns,
                repair_feedback=repair_feedback,
                language=language,
            )
        )
        pass_label = '' if attempt == 0 else f', review #{attempt}'
        proposal, last_exit_code, last_binary, thinking_part = _run_once(current_prompt, pass_label)
        if thinking_part:
            all_thinking_parts.append(thinking_part)

        supplement_dict = _strip_empty(proposal.supplement.model_dump(exclude_none=True))
        validation = validate_supplement(
            mod_path,
            {'supplement': supplement_dict},
            official_package=pkg_dir,
        )
        high_warnings = [
            w
            for w in (validation.get('semantic_warnings') or ())
            if isinstance(w, dict) and w.get('severity') == 'high'
        ]
        needs_review = (not validation.get('valid')) or (bool(supplement_dict) and bool(high_warnings))
        remaining_sec = deadline - time.monotonic()
        if needs_review and attempt + 1 < total_passes and remaining_sec >= 15.0:
            repair_rounds_run += 1
            reason_summary = (
                f'{len(validation.get("errors") or ())} error(s)'
                if not validation.get('valid')
                else f'{len(high_warnings)} high-severity semantic warning(s)'
            )
            emit(
                'semantic_review' if validation.get('valid') else 'validation_retry',
                f'Validation flagged {reason_summary}; running review pass #{repair_rounds_run}',
                {
                    'errors': validation.get('errors') or [],
                    'warnings': [w.get('message', '') for w in high_warnings],
                },
            )
            repair_feedback = {
                'previous_summary': proposal.summary,
                'proposed_supplement': supplement_dict,
                'errors': validation.get('errors') or [],
                'semantic_warnings': high_warnings,
                'simulation_diff': validation.get('simulation_diff') or {},
                'before_after': validation.get('before_after') or {},
            }
            continue
        break

    assert proposal is not None
    duration_sec = round(time.monotonic() - started_at, 2)
    emit(
        'validate',
        f'Validation {"passed" if validation.get("valid") else "found issues"} '
        f'({len(validation.get("items") or ())} item(s), {duration_sec}s)',
    )

    updated_turns = [
        *prior_turns,
        {
            'question': followup,
            'summary': proposal.summary,
            'supplement': supplement_dict,
        },
    ]
    _store_session(sid, {
        'mod_root': str(mod_path),
        'context_bundle': context_bundle,
        'turns': updated_turns,
        'turnCount': turn_count,
    })

    thinking_combined = '\n\n'.join(all_thinking_parts).strip()

    preset = _PRESETS_BY_ID.get(str(cli_id).strip().lower())
    display_model = model.strip() or (preset.name if preset else cli_id)
    return {
        'schemaVersion': SUPPLEMENT_SCHEMA_VERSION,
        'sessionId': sid,
        'turnCount': turn_count,
        'followupQuestion': followup,
        'provider': f'cli:{str(cli_id).strip().lower()}',
        'model': display_model,
        'modDir': str(mod_path),
        'officialPackage': str(pkg_dir) if pkg_dir else '',
        'summary': proposal.summary,
        'findings': list(proposal.findings),
        'thinking': thinking_combined,
        'supplement': supplement_dict,
        'validation': validation,
        'trace': trace,
        'gaps': context_bundle.get('actionable_gaps', {}),
        'usage': {},
        'externalCli': {
            'id': str(cli_id).strip().lower(),
            'binary': last_binary,
            'exitCode': last_exit_code,
            'durationSec': duration_sec,
            'repairRounds': repair_rounds_run,
        },
    }
