"""Static HLSL classifier for EFMI shaders (roadmap 3.3 item 2).

Pure text analysis: nothing here compiles, runs or samples a shader.  It reads
the shader text a mod ships beside its INI and reports the facts roadmap 3.2
grades on -- which texture slots are read, whether a time/frame variable is
read, whether ``SV_Position`` comes from model vertices or is synthesised, and
how many render targets / UAVs are written.  ``classify_mod`` adds the INI side
(which ``CustomShader`` sections use a file, what blend state they set, how
many sections draw with it).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
import re

from studio.pipeline.efmi.ini_parser import parse_ini

CATEGORIES = (
    'static_texture',
    'vertex_deform_compute',
    'time_param_anim',
    'uv_anim',
    'stylized_shading',
    'screen_space_postprocess',
    'ui_panel',
    'overlay_additive',
    'unknown',
)

# Texture slots t100 and up are EFMI private slots (mod constants and scratch
# textures); below that is the game's own binding set.
PRIVATE_SLOT_MIN = 100
# IniParams is the t120 float4 strip whose rows are fed by the INI xN/yN/zN/wN
# keys; N is the row index.
INI_PARAMS_SLOT = 120

DOWNGRADE_TEXT = {
    'static_texture': '静态贴图技巧：离线烘焙进贴图或网格',
    'vertex_deform_compute': '顶点变形：烘焙成 shape key 或骨骼动画',
    'time_param_anim': '时间驱动动画：映射到游戏 shader 参数，不能逐帧更新时拆成离散档位',
    'uv_anim': 'UV 动画：用游戏材质的 flow/scroll 参数，没有则取静态帧',
    'stylized_shading': '风格化着色：借用游戏 shader 的近似功能，做不到就烘焙进 base color',
    'screen_space_postprocess': '全屏/后处理：放弃，仅在报告中标注',
    'ui_panel': '游戏内菜单/面板：不转换',
    'overlay_additive': '加法叠加：折算成静态 emission，否则放弃',
    'unknown': '无法静态分类：需人工对照输入核对',
}

# How the SV_Position a vertex stage outputs was produced.
#   none         no vertex stage writes SV_Position
#   full_screen  a quad or an SV_VertexID point grid synthesised in the shader
#   model        a POSITION input is transformed: model vertices move
POSITION_SOURCES = ('none', 'full_screen', 'model')

_COMMENT_RE = re.compile(r'/\*.*?\*/|//[^\n]*', re.S)
_REGISTER_DECL_RE = re.compile(
    r'\b(Texture\w*|RWTexture\w*|StructuredBuffer|RWStructuredBuffer|Buffer|RWBuffer)'
    r'(?:\s*<[^;=]*?>)?\s*(\w+)\s*:\s*register\(\s*([tdu])\s*(\d+)\s*\)'
)
_UAV_WRITE_RE = re.compile(r'\b(\w+)\s*(?:\.\w+)?\s*\[[^\]]*\]\s*(?:\.\w+\s*)?(?:[-+*/|]?=)(?!=)')
_PS_SEMANTIC_RE = re.compile(r'\bSV_Target(\d*)\b', re.I)
_COMPUTE_SEMANTIC_RE = re.compile(r'\bSV_(?:Dispatch|Group)ThreadID\d*\b')
_VERTEX_ID_RE = re.compile(r'\bSV_VertexID\d*\b', re.I)
_POSITION_INPUT_RE = re.compile(r'\b\w+\s*:\s*POSITION\d*\b', re.I)
# IniParams[87] is the window-rect row every EFMI draw_2d panel shader reads.
PANEL_RECT_ROW = 87
# A pixel shader may write no colour at all and only reject pixels; it is then
# told by clip()/discard with no SV_Target and no vertex/compute stage.
_DISCARD_RE = re.compile(r'\b(?:clip\s*\(|discard\b)')
_POSITION_INPUT_PARAM_RE = re.compile(r'\bfloat[234]\s+(\w+)\s*:\s*SV_Position\d*\b', re.I)
_INI_PARAMS_INDEX_RE = re.compile(r'\bIniParams\s*\[\s*(\d+)\s*\]')
_INI_PARAMS_INT2_RE = re.compile(
    rf'\bt{INI_PARAMS_SLOT}\s*\.\s*Load\s*\(\s*int2\s*\(\s*(\d+)\s*,', re.I
)
_TIME_NAME_RE = re.compile(r'\b\w*time\w*\b|\b\w*frame\w*\b|\b\w*elapsed\w*\b', re.I)
# ``<time-named variable> = IniParams[N]``: the shader text itself says row N
# is a clock, without needing the INI binding.
_TIME_ROW_RE = re.compile(r'\b\w*(?:time|frame|elapsed)\w*\s*=\s*\w+\s*\[\s*(\d+)\s*\]', re.I)
_UV_SCROLL_RE = re.compile(
    r'\b(?:uv|texcoord\d*|v\d+)\s*\.\s*xy\s*[-+*]\s*[^;\n]*\b(?:sin|cos|frac|time|frame)\w*'
)
_DRAW_RE = re.compile(r'^\s*draw\w*\s*=', re.I)
_STAGE_ASSIGN_RE = re.compile(r'^\s*(ps|vs|cs)\s*=\s*(.*?)\s*$', re.I)
_ADDITIVE_BLEND_RE = re.compile(r'^\s*blend(?:\[\d+\])?\s*=\s*ADD\b', re.I)
_INI_COMPONENT_RE = re.compile(r'^\s*([xyzw])\s*(\d+)\s*=\s*(.*?)\s*$')
_TIME_INI_VALUE_RE = re.compile(r'^(?:time|FRAME_NUMBER)$', re.I)
_SHADER_SUFFIX_RE = re.compile(r'\.hlsl$', re.I)


def strip_comments(text: str) -> str:
    """Return ``text`` with ``//`` and ``/* */`` comments blanked (newlines kept)."""
    def _blank(match: re.Match[str]) -> str:
        return '\n' * match.group(0).count('\n')

    return _COMMENT_RE.sub(_blank, text)


@dataclass
class ShaderFacts:
    """What one shader text declares and reads, before any grading."""

    filename: str | None = None
    stages: list[str] = field(default_factory=list)
    stage: str = 'unknown'
    texture_slots: list[int] = field(default_factory=list)
    private_slots: list[int] = field(default_factory=list)
    uav_registers: list[str] = field(default_factory=list)
    ini_params_reads: list[int] = field(default_factory=list)
    time_names: list[str] = field(default_factory=list)
    # IniParams rows the text itself names as clock values.
    text_time_indices: list[int] = field(default_factory=list)
    writes_sv_position: bool = False
    position_source: str = 'none'
    screen_addressed: bool = False
    uv_scroll: bool = False
    clip_only: bool = False
    render_targets: int = 0
    uav_writes: bool = False


@dataclass
class ShaderClassification:
    filename: str | None
    stage: str
    category: str
    downgrade: str
    reasons: list[str]
    texture_slots: list[int]
    private_slots: list[int]
    ini_params_reads: list[int]
    time_indices: list[int]
    time_names: list[str]
    text_time_indices: list[int]
    writes_sv_position: bool = False
    position_source: str = 'none'
    screen_addressed: bool = False
    uv_scroll: bool = False
    clip_only: bool = False
    render_targets: int = 0
    uav_writes: bool = False
    uav_registers: list[str] = field(default_factory=list)


def analyze_hlsl(text: str, *, filename: str | None = None) -> ShaderFacts:
    """Collect the static facts of one shader text (comments removed first)."""
    code = strip_comments(text)
    facts = ShaderFacts(filename=filename)
    uav_names: set[str] = set()
    ini_param_names: set[str] = set()

    for match in _REGISTER_DECL_RE.finditer(code):
        kind, name, cls, number = match.groups()
        number = int(number)
        if cls.lower() == 't' and not kind.lower().startswith('rw'):
            bucket = facts.private_slots if number >= PRIVATE_SLOT_MIN else facts.texture_slots
            bucket.append(number)
            if number == INI_PARAMS_SLOT:
                ini_param_names.add(name)
        elif cls.lower() == 'u':
            facts.uav_registers.append(f'u{number}')
            uav_names.add(name)

    has_position_input = _POSITION_INPUT_RE.search(code) is not None
    # SV_Position in a pixel stage is a screen-coordinate *input*; only a
    # vertex stage produces it.  A vertex stage is told by POSITION input or
    # SV_VertexID, and by nothing once the file holds only a pixel shader.
    has_vertex_stage = has_position_input or _VERTEX_ID_RE.search(code) is not None
    if _COMPUTE_SEMANTIC_RE.search(code):
        facts.stages.append('cs')
    if _PS_SEMANTIC_RE.search(code):
        facts.stages.append('ps')
    if has_vertex_stage:
        facts.stages.append('vs')
    facts.render_targets = len({m.group(1) for m in _PS_SEMANTIC_RE.finditer(code)})
    facts.clip_only = (
        facts.render_targets == 0
        and not has_vertex_stage
        and 'cs' not in facts.stages
        and _DISCARD_RE.search(code) is not None
    )
    if facts.clip_only:
        facts.stages.append('ps')
    facts.stage = 'unknown' if not facts.stages else (facts.stages[0] if len(facts.stages) == 1 else 'multi')

    if has_vertex_stage:
        facts.writes_sv_position = True
        facts.position_source = 'model' if has_position_input else 'full_screen'

    facts.uav_writes = any(m.group(1) in uav_names for m in _UAV_WRITE_RE.finditer(code))
    if 'ps' in facts.stages:
        # A pixel shader that indexes textures by its own SV_Position input
        # works in screen space (composite / full-screen pass); character
        # shaders index by UV or by temporary registers instead.
        position_params = [m.group(1) for m in _POSITION_INPUT_PARAM_RE.finditer(code)]
        screen_addr = re.compile(
            r'\bint[23]\s*\(\s*(?:int2\s*\()?\s*(?:' + '|'.join(map(re.escape, position_params)) + r')\s*\.\s*xy'
        ) if position_params else None
        facts.screen_addressed = screen_addr is not None and screen_addr.search(code) is not None
        facts.uv_scroll = _UV_SCROLL_RE.search(code) is not None

    indices = {int(m.group(1)) for m in _INI_PARAMS_INDEX_RE.finditer(code)}
    for name in ini_param_names:
        pattern = _ini_param_load_pattern(name)
        indices |= {int(m.group(1), 16) for m in pattern.finditer(code)}
    indices |= {int(m.group(1)) for m in _INI_PARAMS_INT2_RE.finditer(code)}
    facts.ini_params_reads = sorted(indices)
    facts.time_names = sorted({m.group(0) for m in _TIME_NAME_RE.finditer(code)})
    rows = {int(m.group(1)) for m in _TIME_ROW_RE.finditer(code)}
    facts.text_time_indices = sorted(rows & indices)
    return facts


def _ini_param_load_pattern(name: str) -> re.Pattern[str]:
    """``<name>.Load(asint(uint4(0xNN..`` rows read from a t120 alias."""
    return re.compile(
        rf'\b{re.escape(name)}\s*\.\s*Load\s*\(\s*(?:asint\s*\(\s*)?uint4\s*\(\s*0x([0-9a-fA-F]+)u?',
        re.I,
    )


def _grade(
    facts: ShaderFacts,
    *,
    additive: bool = False,
    ini_time_indices: frozenset[int] = frozenset(),
    panel_row_read: bool = False,
) -> ShaderClassification:
    """Bucket shader facts into one roadmap 3.2 category.

    ``additive`` and ``ini_time_indices`` / ``panel_row_read`` come from the
    INI sections that use the shader; ``classify_hlsl`` passes them as unset.
    Order is most decisive first: a vertex stage that moves model vertices or
    a compute shader outranks anything its pixel stage does.
    """
    reasons: list[str] = []
    clock_rows = sorted(ini_time_indices | set(facts.text_time_indices))
    if ini_time_indices and facts.text_time_indices:
        reasons.append('时间行由 INI 绑定和着色器文本共同确认')
    if facts.stage == 'cs':
        category = 'vertex_deform_compute'
        reasons.append('计算着色器' + ('，写 UAV ' + ','.join(facts.uav_registers) if facts.uav_writes else ''))
    elif facts.position_source == 'model':
        category = 'vertex_deform_compute'
        reasons.append('顶点阶段有 POSITION 输入并输出 SV_Position：改模型顶点')
    elif panel_row_read and facts.position_source == 'full_screen':
        category = 'ui_panel'
        reasons.append(f'合成四边形顶点并读 IniParams[{PANEL_RECT_ROW}] 窗口矩形行（draw_2d 面板约定）')
    elif facts.position_source == 'full_screen':
        category = 'screen_space_postprocess'
        reasons.append('顶点阶段只由 SV_VertexID 合成四边形/点阵，不读模型顶点')
    elif facts.stage == 'unknown':
        category = 'unknown'
        reasons.append('未发现 SV_Target / SV_Position / 线程组语义')
    elif additive:
        category = 'overlay_additive'
        reasons.append('引用它的 INI 段设置 blend = ADD')
    elif clock_rows:
        category = 'time_param_anim'
        if ini_time_indices:
            reasons.append('IniParams 行 ' + ','.join(map(str, sorted(ini_time_indices))) + ' 在 INI 里绑定 time/FRAME_NUMBER')
        if facts.text_time_indices:
            reasons.append('时间命名的变量读取 IniParams 行 ' + ','.join(map(str, facts.text_time_indices)))
    elif facts.screen_addressed:
        category = 'screen_space_postprocess'
        reasons.append('像素按 SV_Position.xy 屏幕坐标 Load 贴图')
    elif facts.uv_scroll:
        category = 'uv_anim'
        reasons.append('UV 坐标随时间函数偏移')
    elif facts.clip_only:
        category = 'static_texture'
        reasons.append('无 SV_Target 输出，只按贴图裁剪像素（clip/discard 遮罩）')
    elif facts.private_slots:
        category = 'stylized_shading'
        reasons.append('采样私有槽 ' + ','.join(f't{n}' for n in sorted(set(facts.private_slots))))
    elif facts.texture_slots:
        category = 'static_texture'
        reasons.append('只采样游戏贴图槽')
    else:
        category = 'unknown'
        reasons.append('像素着色器，无贴图槽与可识别的时间/UV 特征')
    if facts.time_names:
        reasons.append('着色器内时间相关标识符: ' + ','.join(facts.time_names))
    return ShaderClassification(
        filename=facts.filename,
        stage=facts.stage,
        category=category,
        downgrade=DOWNGRADE_TEXT[category],
        reasons=reasons,
        texture_slots=list(facts.texture_slots),
        private_slots=list(facts.private_slots),
        ini_params_reads=list(facts.ini_params_reads),
        time_indices=sorted(ini_time_indices | set(facts.text_time_indices)),
        time_names=list(facts.time_names),
        text_time_indices=list(facts.text_time_indices),
        writes_sv_position=facts.writes_sv_position,
        position_source=facts.position_source,
        screen_addressed=facts.screen_addressed,
        uv_scroll=facts.uv_scroll,
        clip_only=facts.clip_only,
        render_targets=facts.render_targets,
        uav_writes=facts.uav_writes,
        uav_registers=list(facts.uav_registers),
    )


def classify_hlsl(text: str, *, filename: str | None = None) -> ShaderClassification:
    """Return the roadmap 3.2 bucket for one shader text.

    Text only: INI-side facts (additive blend, INI time binding) are not
    available, so they are reported as absent.
    """
    facts = analyze_hlsl(text, filename=filename)
    return _grade(facts, panel_row_read=PANEL_RECT_ROW in facts.ini_params_reads)


def _resolve_shader_path(root: Path, ini_path: Path, value: str) -> Path | None:
    """Map an INI ``ps = <path>`` value onto a file under ``root``."""
    name = value.split(';')[0].strip().strip('"')
    if not name or name.lower() == 'null':
        return None
    name = name.replace('\\', '/')
    for base in (ini_path.parent, root):
        candidate = base / name.lstrip('./')
        resolved = candidate.resolve()
        if resolved.is_file() and root.resolve() in resolved.parents:
            return resolved
    matches = sorted(p.resolve() for p in root.rglob(Path(name).name) if p.is_file())
    return matches[0] if len(matches) == 1 else None


def _section_ini_facts(section) -> dict:
    """Shader stages, blend and IniParams component bindings of one INI section."""
    stages: set[str] = set()
    shaders: dict[str, Path | None] = {}
    additive = False
    components: dict[int, set[str]] = {}
    draws = 0
    for raw in section.lines:
        stage_match = _STAGE_ASSIGN_RE.match(raw)
        if stage_match:
            stage, value = stage_match.group(1).lower(), stage_match.group(2)
            if value.lower() != 'null':
                stages.add(stage)
                shaders[stage] = value
            continue
        if _DRAW_RE.match(raw):
            draws += 1
        elif _ADDITIVE_BLEND_RE.match(raw):
            additive = True
        else:
            comp = _INI_COMPONENT_RE.match(raw)
            if comp:
                components.setdefault(int(comp.group(2)), set()).add(comp.group(3).strip())
    return {
        'stages': stages, 'shaders': shaders, 'additive': additive,
        'components': components, 'draws': draws,
    }


def _time_rows(section_facts: dict) -> set[int]:
    """IniParams rows this INI section binds to ``time`` / ``FRAME_NUMBER``."""
    return {
        row
        for row, values in section_facts['components'].items()
        if any(_TIME_INI_VALUE_RE.match(v) for v in values)
    }


def classify_mod(root: Path) -> dict:
    """Classify every ``.hlsl`` under ``root`` together with the INI files that use it.

    Returns ``{'files': [...], 'summary': {...}}``.  Each file entry holds the
    ``classify_hlsl`` fields plus INI-side facts: the sections referencing it
    and their kinds (``CustomShader`` / other), their stage keys, blend, how
    many reference it, and which IniParams rows bound to time/FRAME_NUMBER.
    """
    root = Path(root)
    root_resolved = root.resolve()
    ini_files = sorted(p for p in root.rglob('*.ini') if 'disabled' not in p.name.lower())
    uses: dict[Path, dict] = {}
    for ini_path in ini_files:
        try:
            _pre, sections = parse_ini(ini_path)
        except OSError:
            continue
        # IniParams rows are per-frame global state: the INI sets ``yN = time``
        # in one section (typically [Present]) and a CustomShader section
        # elsewhere reads the row, so time bindings are file-wide.
        section_facts = [(section, _section_ini_facts(section)) for section in sections]
        file_time_rows: set[int] = set().union(*(_time_rows(facts) for _s, facts in section_facts))
        for section, facts in section_facts:
            for stage, value in facts['shaders'].items():
                if not _SHADER_SUFFIX_RE.search(value.split(';')[0].strip()):
                    continue
                target = _resolve_shader_path(root_resolved, ini_path, value)
                if target is None:
                    continue
                entry = uses.setdefault(target, {'sections': [], 'stages': set(), 'additive': False,
                                                 'time_rows': set(), 'custom_shader': False, 'draws': 0})
                is_custom = section.name.lower().startswith('customshader')
                entry['sections'].append(f'{ini_path.name}:{section.name}')
                entry['stages'].add(stage)
                entry['additive'] |= facts['additive']
                entry['custom_shader'] |= is_custom
                entry['draws'] += facts['draws']
                entry['time_rows'] |= file_time_rows

    files = []
    counts: Counter[str] = Counter()
    for path in sorted(p for p in root.rglob('*.hlsl') if p.resolve() != root_resolved):
        try:
            text = path.read_text(encoding='utf-8-sig', errors='replace')
        except OSError:
            continue
        rel = path.resolve().relative_to(root_resolved).as_posix()
        facts = analyze_hlsl(text, filename=rel)
        use = uses.get(path.resolve())
        result = _grade(
            facts,
            additive=bool(use and use['additive']),
            ini_time_indices=frozenset(row for row in use['time_rows'] if row in facts.ini_params_reads) if use else frozenset(),
            panel_row_read=PANEL_RECT_ROW in facts.ini_params_reads,
        )
        entry = asdict(result)
        entry['referenced'] = use is not None
        entry['reference_count'] = len(use['sections']) if use else 0
        entry['ini_sections'] = use['sections'] if use else []
        entry['ini_stages'] = sorted(use['stages']) if use else []
        entry['ini_additive'] = bool(use and use['additive'])
        entry['ini_custom_shader'] = bool(use and use['custom_shader'])
        entry['ini_time_rows'] = sorted(use['time_rows']) if use else []
        entry['multi_pass'] = bool(use and len(use['sections']) > 1)
        counts[result.category] += 1
        files.append(entry)
    summary = {
        'root': str(root),
        'file_count': len(files),
        'referenced_count': sum(1 for f in files if f['referenced']),
        'category_counts': {name: counts.get(name, 0) for name in CATEGORIES},
        'multi_pass_count': sum(1 for f in files if f['multi_pass']),
    }
    return {'files': files, 'summary': summary}
