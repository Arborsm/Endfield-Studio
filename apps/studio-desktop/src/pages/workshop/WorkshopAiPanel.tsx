/**
 * AI-Native Workshop Copilot Panel:
 * - Chat-first Operate-mode workbench (compact status strip, scrollable conversation +
 *   real-time progress/tool trace stream, unified live 3D physics preview, bottom composer)
 * - Supports switching between Cloud LLM+Vision reasoning and instant Local Planner + UniRig GPU
 * - State (messages, running, live progress) is lifted into WorkshopPage so switching to
 *   Manual Fine-Tuning never loses chat history or in-flight execution.
 */
import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Spinner, Text, Textarea } from '@fluentui/react-components';
import { HandDragIcon, MotionIcon } from '../../components/Icons';
import { MarkdownView } from '../../components/MarkdownView';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  AiRiggingStatusResult,
  AutoRigSolveResult,
  WorkshopAiToolTraceEntry,
} from '../../rpc/schema';
import type { SkirtPreviewOptions } from '../../viewer/skirtPreview';

export interface AiChatEntry {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  modeUsed?: string;
  toolTrace?: WorkshopAiToolTraceEntry[];
  error?: boolean;
}

export interface AiLiveProgress {
  percent: number;
  message: string;
  elapsedSec: number;
  steps: WorkshopAiToolTraceEntry[];
}

function smoothnessPlain(p95: number, t: ReturnType<typeof useTranslation>['t']): string {
  if (p95 <= 0.16) return t('workshop.autorig.smoothGreat', '平滑');
  if (p95 <= 0.28) return t('workshop.autorig.smoothOk', '良好');
  return t('workshop.autorig.smoothSharp', '偏硬');
}

function formatModeBadge(mode: string | undefined, t: ReturnType<typeof useTranslation>['t']): string {
  if (!mode) return '';
  if (mode.startsWith('llm:')) {
    return mode.includes('+vision')
      ? t('workshop.ai.badgeLlmVision', 'AI 视觉')
      : t('workshop.ai.badgeLlm', '云端 AI');
  }
  if (mode.includes('fallback')) {
    return t('workshop.ai.badgeFallback', '本地回退');
  }
  return t('workshop.ai.badgeLocal', '本地规划');
}

const TOOL_LABELS: Record<string, string> = {
  autorig_inspect_package: '扫描部件',
  autorig_detect: '识别片区',
  autorig_solve: '生骨与权重',
  deps_ai_rigging_status: '检查模型',
  workshop_apply_preset: '套用预设',
  workshop_patch_spec: '更新配置',
  autorig_apply: '写回校验',
  llm_fallback: '降级本地',
};

export function WorkshopAiPanel({
  packageDir,
  solution,
  previewOptions,
  messages,
  running,
  liveProgress,
  preferLlm,
  forceGrabActive,
  quickMotionActive,
  quickMotionLoading,
  onPreferLlmChange,
  onRunPrompt,
  onClearMessages,
  onSolution,
  onPreviewOptions,
  onToggleForceGrab,
  onToggleQuickSprint,
  onSwitchToManual,
  onApplied,
  onToast,
}: {
  packageDir: string;
  solution: AutoRigSolveResult | null;
  previewOptions: SkirtPreviewOptions;
  messages: AiChatEntry[];
  running: boolean;
  liveProgress: AiLiveProgress | null;
  preferLlm: boolean;
  forceGrabActive: boolean;
  quickMotionActive: boolean;
  quickMotionLoading: boolean;
  onPreferLlmChange: (next: boolean) => void;
  onRunPrompt: (prompt: string) => void;
  onClearMessages: () => void;
  onSolution: (res: AutoRigSolveResult | null) => void;
  onPreviewOptions: (patch: Partial<SkirtPreviewOptions>) => void;
  onToggleForceGrab: () => void;
  onToggleQuickSprint: () => void;
  onSwitchToManual: (tab?: string) => void;
  onApplied: () => void;
  onToast: (msg: string, tone?: 'info' | 'success' | 'warning' | 'error') => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState('');
  const [applying, setApplying] = useState(false);
  const [expandedTraceIds, setExpandedTraceIds] = useState<Record<string, boolean>>({});
  const [presetCat, setPresetCat] = useState<'cloth' | 'material' | 'interact' | 'tune'>('cloth');
  const [presetDeckOpen, setPresetDeckOpen] = useState(false);
  const [aiRigStatus, setAiRigStatus] = useState<AiRiggingStatusResult | null>(null);
  const streamEndRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    let alive = true;
    void call('deps.aiRigging.status', { probeHardware: true })
      .then((res) => {
        if (alive) setAiRigStatus(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    streamEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, liveProgress?.steps.length, running]);

  const presetGroups: ReadonlyArray<{
    id: 'cloth' | 'material' | 'interact' | 'tune';
    label: string;
    items: ReadonlyArray<{ label: string; prompt: string }>;
  }> = [
    {
      id: 'cloth',
      label: t('workshop.ai.catCloth', '布料物理'),
      items: [
        {
          label: t('workshop.ai.chipSkirt', '短裙去绑腿'),
          prompt: '自动扫描全部部件并识别绑在大腿上的裙子，生成规整裙骨链、平滑蒙皮权重与大腿防穿模胶囊，并核查预览与体检结果。',
        },
        {
          label: t('workshop.ai.chipSheerSkirt', '轻盈纱裙飘动'),
          prompt: '按轻盈纱裙/百褶手感为裙摆生成规整骨链、平滑权重与大腿防穿模胶囊，提升飘逸度。',
        },
        {
          label: t('workshop.ai.chipLongSkirt', '长裙礼服加骨'),
          prompt: '这是一个长裙/礼服模型，请扫描全部部件找出过膝或落地主裙摆（避开丝袜和腿链），按长裙模式生成多节骨链、大腿+小腿防穿模胶囊与平滑权重。',
        },
        {
          label: t('workshop.ai.chipSleeve', '宽袖摆物理'),
          prompt: '请扫描全部部件找出宽袖摆/振袖（袖子），按 sleeve 模式挂载到左右上臂/前臂，生成向下垂坠的袖摆骨链、平滑权重与躯干+手臂防穿模胶囊。',
        },
        {
          label: t('workshop.ai.chipCoat', '大衣披风下摆'),
          prompt: '为大衣或披风下摆自动生成开放布面骨链、挺括礼服手感物理与腿部防穿模碰撞体。',
        },
        {
          label: t('workshop.ai.chipRibbonHair', '长发 / 飘带物理'),
          prompt: '识别飘带/丝带或长发马尾下摆，生成柔和物理骨链与平滑蒙皮权重。',
        },
      ],
    },
    {
      id: 'material',
      label: t('workshop.ai.catMaterial', '材质光效'),
      items: [
        {
          label: t('workshop.ai.chipGlow', '霓虹彩虹流光'),
          prompt: '为当前选中部件添加霓虹彩虹流光特效预设。',
        },
        {
          label: t('workshop.ai.chipSweep', '定向扫光特效'),
          prompt: '为当前选中部件添加纹身方向扫光特效。',
        },
        {
          label: t('workshop.ai.chipSheerMat', '半透轻纱薄布'),
          prompt: '将当前选中部件改为半透轻纱薄布并附带不透明度滑块。',
        },
        {
          label: t('workshop.ai.chipGlossy', '油亮丝袜漆皮'),
          prompt: '为当前选中部件套用油亮丝袜/漆皮高光材质，提升光滑度与反射质感。',
        },
        {
          label: t('workshop.ai.chipFresnel', '边缘轮廓辉光'),
          prompt: '为当前选中部件叠加菲涅尔边缘轮廓辉光效果。',
        },
        {
          label: t('workshop.ai.chipMetallic', '金属质感增强'),
          prompt: '增强当前选中部件的金属光泽与装甲高光反射。',
        },
      ],
    },
    {
      id: 'interact',
      label: t('workshop.ai.catInteract', '互动特效'),
      items: [
        {
          label: t('workshop.ai.chipHeadPat', '摸头微笑互动'),
          prompt: '自动匹配头部骨骼添加摸头微笑互动预设。',
        },
        {
          label: t('workshop.ai.chipChestDrag', '胸部弹性拖拽'),
          prompt: '自动匹配胸部骨骼添加胸部弹性拖拽与附加物理。',
        },
        {
          label: t('workshop.ai.chipLookAt', '视线跟随鼠标'),
          prompt: '为角色头部添加视线跟随鼠标（LookAt）实时跟随效果。',
        },
        {
          label: t('workshop.ai.chipDissolve', '赛博消融切换'),
          prompt: '为模组开启赛博消融渐变切换特效。',
        },
        {
          label: t('workshop.ai.chipRain', '雨天湿身水痕'),
          prompt: '为模组开启雨天湿身与身体水痕质感效果。',
        },
        {
          label: t('workshop.ai.chipBreathGlow', '呼吸自发光'),
          prompt: '为当前选中部件添加呼吸自发光特效。',
        },
      ],
    },
    {
      id: 'tune',
      label: t('workshop.ai.catTune', '体检调优'),
      items: [
        {
          label: t('workshop.ai.chipInspect', '扫描全部部件'),
          prompt: '扫描当前 Mod 的全部 LOD0 部件，列出各部件角色和绑腿情况，不要改动网格。',
        },
        {
          label: t('workshop.ai.chipAntiClip', '加厚防穿模重算'),
          prompt: '增大腿部防穿模胶囊余量并加密骨链重新求解裙摆权重，减少跨步穿模。',
        },
        {
          label: t('workshop.ai.chipSmooth', '柔化权重边缘'),
          prompt: '提高权重平滑度重新求解，消除裙摆或布料边缘折痕与拉扯尖刺。',
        },
        {
          label: t('workshop.ai.chipMatte', '哑光丝绒去油'),
          prompt: '将当前选中部件改为哑光丝绒材质，去除多余油光反射。',
        },
      ],
    },
  ];

  const activePresetGroup = presetGroups.find((g) => g.id === presetCat) ?? presetGroups[0];

  const submitPrompt = (text: string) => {
    const clean = text.trim();
    if (!clean || !packageDir || running) return;
    setPrompt('');
    setPresetDeckOpen(false);
    onRunPrompt(clean);
  };

  const handleApplySolution = async () => {
    if (!solution?.solutionPath || applying) return;
    setApplying(true);
    try {
      const { auditCloth } = await import('./clothAudit');
      let current = solution;
      for (let attempt = 0; attempt < 3; attempt++) {
        const solutionPath = current.solutionPath;
        const staged = await call('workshop.autorig.apply', { solutionPath, stageOnly: true });
        const motion = await auditCloth(current.packageDir, staged.targetDir);
        const res = await call('workshop.autorig.apply', {
          solutionPath,
          candidateId: staged.candidateId,
          motion,
          backupLabel: 'AI 工坊自动布料加骨与物理',
        });
        if (res.ok) {
          onToast(t('workshop.autorig.applied', '已自动备份并写回 Mod'), 'success');
          onApplied();
          return;
        }
        const retry = current.retryParams ?? solution.retryParams;
        const hasOuter = current.layers.some((l) => l.role === 'outer' && l.affectedVertices > 0);
        if (!retry || attempt === 2 || (attempt === 1 && !hasOuter)) {
          const details = res.motion?.reasons?.join('; ') ?? '';
          onToast(details || t('workshop.autorig.rejected', '动作验收未通过，原包未修改。'), 'warning');
          return;
        }
        current = await call('workshop.autorig.solve', {
          ...retry,
          preserveNative: attempt === 1,
        });
        onSolution(current);
      }
    } catch (err) {
      const firstLine = String(err).split(/\r?\n/)[0]?.slice(0, 180) || String(err);
      onToast(firstLine, 'error');
    } finally {
      setApplying(false);
    }
  };

  const readyUnirig =
    Boolean(aiRigStatus?.runtime?.installed) &&
    (aiRigStatus?.models ?? []).some((m) => m.installed && m.id === 'unirig-skin-v1');
  const gpuName = aiRigStatus?.hardware?.gpus?.[0]?.name || '';
  const hasGpu = Boolean(
    aiRigStatus?.hardware?.hasNvidia || aiRigStatus?.hardware?.directmlCandidate,
  );
  const ev = solution?.evaluation;

  return (
    <div className="ws-ai-root">
      {/* Compact Top Status & Planner Mode Bar */}
      <div className="ws-ai-topbar">
        <div className="ws-ai-engine-row">
          <StatusPill tone={readyUnirig ? 'success' : 'neutral'} title={gpuName || undefined}>
            {readyUnirig
              ? t('workshop.rig.aiActiveShort', 'UniRig GPU')
              : t('workshop.rig.geoActiveShort', '几何引擎')}
          </StatusPill>
          <button
            type="button"
            className="ws-rig-link-btn"
            onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
          >
            {readyUnirig
              ? t('workshop.ai.modelsShort', '本地模型')
              : t('workshop.rig.installUnirig', '去安装 →')}
          </button>
        </div>

        <div className="ws-ai-mode-pill" role="group" aria-label={t('workshop.ai.plannerMode', '规划模式')}>
          <button
            type="button"
            className="ws-ai-mode-opt"
            data-active={preferLlm ? '1' : undefined}
            disabled={running}
            onClick={() => onPreferLlmChange(true)}
            title={t('workshop.ai.modeLlmTip', '使用已配置大模型 + 视觉多步分析（更智能，约 30-50 秒）')}
          >
            {t('workshop.ai.modeLlm', '云端 AI')}
          </button>
          <button
            type="button"
            className="ws-ai-mode-opt"
            data-active={!preferLlm ? '1' : undefined}
            disabled={running}
            onClick={() => onPreferLlmChange(false)}
            title={t('workshop.ai.modeFastTip', '跳过大模型对话，直接调用本地规划器 + UniRig GPU（约 10-15 秒）')}
          >
            {t('workshop.ai.modeFast', '极速本地')}
          </button>
        </div>
      </div>

      {!readyUnirig && hasGpu ? (
        <div className="ws-rig-gpu-hint">
          <Text size={100} style={{ color: 'var(--studio-text-muted)', flex: 1 }}>
            {t(
              'workshop.rig.gpuHintShort',
              '检测到 {{gpu}}，安装 UniRig 后可启用本地 GPU 神经蒙皮。',
              { gpu: gpuName || aiRigStatus?.hardware?.recommendedBackend?.toUpperCase() || 'GPU' },
            )}
          </Text>
          <button
            type="button"
            className="ws-rig-link-btn"
            onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
          >
            {t('workshop.rig.installUnirig', '去安装 →')}
          </button>
        </div>
      ) : null}

      {/* Scrollable Middle Stream: Quick Actions / Conversation / Live Preview */}
      <div className="ws-ai-scroll">
        {messages.length === 0 && !running ? (
          <div className="ws-ai-empty">
            <div className="ws-ai-empty-copy">
              {t('workshop.ai.emptyPrompt', '免写提示词，直接点下方分类预设一键执行')}
            </div>
            <div className="ws-ai-cat-bar" role="tablist">
              {presetGroups.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  role="tab"
                  aria-selected={presetCat === g.id}
                  className="ws-ai-cat-pill"
                  data-active={presetCat === g.id ? '1' : undefined}
                  onClick={() => setPresetCat(g.id)}
                >
                  {g.label}
                </button>
              ))}
            </div>
            <div className="ws-ai-quick-grid">
              {activePresetGroup.items.map((q) => (
                <button
                  key={q.label}
                  type="button"
                  className="ws-ai-quick-btn"
                  disabled={running || !packageDir}
                  onClick={() => submitPrompt(q.prompt)}
                >
                  {q.label}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <div className="ws-ai-stream">
            <div className="ws-ai-stream-head">
              <span className="ws-field-label">{t('workshop.ai.sessionTitle', '制作对话')}</span>
              {!running && messages.length > 0 ? (
                <button type="button" className="ws-rig-link-btn" onClick={onClearMessages}>
                  {t('common.clear', '清空')}
                </button>
              ) : null}
            </div>

            {messages.map((m) => {
              const traceOpen = Boolean(expandedTraceIds[m.id]);
              const traceCount = m.toolTrace?.length ?? 0;
              const totalMs = (m.toolTrace ?? []).reduce((acc, tr) => acc + (tr.elapsedMs || 0), 0);
              return (
                <div key={m.id} className="ws-ai-msg" data-role={m.role} data-error={m.error ? '1' : undefined}>
                  {m.role === 'assistant' ? (
                    <div className="ws-ai-msg-meta">
                      <strong>{t('workshop.ai.assistantName', 'AI 工坊')}</strong>
                      {m.modeUsed ? (
                        <span className="ws-ai-mode-tag">{formatModeBadge(m.modeUsed, t)}</span>
                      ) : null}
                      {traceCount > 0 ? (
                        <button
                          type="button"
                          className="ws-ai-trace-toggle"
                          onClick={() =>
                            setExpandedTraceIds((prev) => ({ ...prev, [m.id]: !prev[m.id] }))
                          }
                        >
                          {t('workshop.ai.stepsSummary', '{{count}} 步 · {{sec}}s', {
                            count: traceCount,
                            sec: (totalMs / 1000).toFixed(1),
                          })}{' '}
                          {traceOpen ? '▴' : '▾'}
                        </button>
                      ) : null}
                    </div>
                  ) : null}

                  {traceOpen && m.toolTrace?.length ? (
                    <div className="ws-ai-trace-list">
                      {m.toolTrace.map((tr, i) => (
                        <div key={i} className="ws-ai-trace-row" data-ok={tr.ok ? '1' : '0'}>
                          <span className="ws-ai-trace-name">
                            {TOOL_LABELS[tr.tool] || tr.tool}
                          </span>
                          <span className="ws-ai-trace-text">{tr.summary}</span>
                          <span className="ws-ai-trace-ms">
                            {tr.elapsedMs >= 1000
                              ? `${(tr.elapsedMs / 1000).toFixed(1)}s`
                              : `${Math.round(tr.elapsedMs)}ms`}
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : null}

                  {m.role === 'assistant' ? (
                    <MarkdownView markdown={m.text} compact className="ws-ai-md" />
                  ) : (
                    <div className="ws-ai-msg-body">{m.text}</div>
                  )}
                </div>
              );
            })}

            {/* Live Running Progress & Real-time Step Stream */}
            {running && liveProgress ? (
              <div className="ws-ai-live-box" role="status" aria-live="polite">
                <div className="ws-rig-progress-head">
                  <span className="ws-rig-progress-msg" title={liveProgress.message}>
                    {liveProgress.message}
                  </span>
                  <span className="ws-rig-num">
                    {liveProgress.percent}% · {liveProgress.elapsedSec}s
                  </span>
                </div>
                <div className="ws-rig-bar-track">
                  <div
                    className="ws-rig-bar-fill ws-rig-bar-animated"
                    style={{ width: `${Math.max(5, liveProgress.percent)}%` }}
                  />
                </div>
                {liveProgress.steps.length > 0 ? (
                  <div className="ws-ai-trace-list">
                    {liveProgress.steps.map((tr, i) => (
                      <div key={i} className="ws-ai-trace-row" data-ok={tr.ok ? '1' : '0'}>
                        <span className="ws-ai-trace-name">
                          {TOOL_LABELS[tr.tool] || tr.tool}
                        </span>
                        <span className="ws-ai-trace-text">{tr.summary}</span>
                        <span className="ws-ai-trace-ms">
                          {tr.elapsedMs >= 1000
                            ? `${(tr.elapsedMs / 1000).toFixed(1)}s`
                            : `${Math.round(tr.elapsedMs)}ms`}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        )}

        {/* Unified Live Auto-Rig Preview & Physics Test Strip */}
        {solution && ev ? (
          <div className="ws-ai-result-sec">
            <div className="ws-rig-section-head">
              <strong className="ws-rig-heading">
                {t('workshop.ai.previewTitle', '当前布料预览')}
              </strong>
              <StatusPill tone={ev.grade === 'pass' ? 'success' : ev.grade === 'warn' ? 'warning' : 'error'}>
                {ev.grade === 'pass'
                  ? t('workshop.rig.gradePass', '体检通过')
                  : ev.grade === 'warn'
                    ? t('workshop.rig.gradeWarn', '可微调')
                    : t('workshop.rig.gradeFail', '需调整')}{' '}
                · {solution.rig.bones.length}
                {t('workshop.ai.boneUnit', '骨')}
              </StatusPill>
            </div>

            <div className="ws-rig-metrics">
              <div className="ws-rig-metric-cell">
                <span className="ws-rig-metric-lbl">{t('workshop.rig.metricLegPlain', '残余绑腿')}</span>
                <strong className="ws-rig-num">{(ev.residualLegWeightMean * 100).toFixed(1)}%</strong>
              </div>
              <div className="ws-rig-metric-cell" title={`P95 = ${ev.weightSmoothnessP95Delta.toFixed(2)}`}>
                <span className="ws-rig-metric-lbl">{t('workshop.rig.metricSmoothPlain', '过渡平滑')}</span>
                <strong className="ws-rig-num">{smoothnessPlain(ev.weightSmoothnessP95Delta, t)}</strong>
              </div>
              <div className="ws-rig-metric-cell">
                <span className="ws-rig-metric-lbl">{t('workshop.rig.metricPenPlain', '跨步穿模')}</span>
                <strong className="ws-rig-num">{ev.runningSimulation.maxPenetrationMm.toFixed(1)} mm</strong>
              </div>
            </div>

            {/* Live Physics Test Controls */}
            <div className="ws-ai-sim-row">
              <button
                type="button"
                className="ws-rig-sim-btn"
                data-active={forceGrabActive ? '1' : undefined}
                onClick={onToggleForceGrab}
                title={t('workshop.rig.dragTestTip', '开启后在 3D 视口左键按住布料或部位拖动，即可施加拉力并观察松手回弹')}
              >
                <HandDragIcon size={11} />
                <span>{t('workshop.rig.dragTestShort', '拖拽拉扯')}</span>
              </button>
              <button
                type="button"
                className="ws-rig-sim-btn"
                data-active={previewOptions.simulatePhysics ? '1' : undefined}
                onClick={() => onPreviewOptions({ simulatePhysics: !previewOptions.simulatePhysics })}
              >
                <span>{t('workshop.autorig.visSim', '微风摆动')}</span>
              </button>
              <button
                type="button"
                className="ws-rig-sim-btn"
                data-active={quickMotionActive ? '1' : undefined}
                disabled={quickMotionLoading}
                onClick={onToggleQuickSprint}
              >
                {quickMotionLoading ? <Spinner size="extra-tiny" /> : <MotionIcon size={11} />}
                <span>
                  {quickMotionActive
                    ? t('workshop.rig.stopSprint', '停止动作')
                    : t('workshop.rig.quickSprint', '小跑验收')}
                </span>
              </button>
            </div>

            <div className="ws-rig-chip-wrap">
              {(
                [
                  ['showHeatmap', t('workshop.autorig.visHeatmap', '权重热力图')],
                  ['showBones', t('workshop.autorig.visBones', '骨链')],
                  ['showColliders', t('workshop.autorig.visColliders', '防穿模胶囊')],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  className="ws-rig-layer-pill"
                  data-active={previewOptions[key] ? '1' : undefined}
                  onClick={() => onPreviewOptions({ [key]: !previewOptions[key] })}
                >
                  {label}
                </button>
              ))}
            </div>

            <div className="ws-rig-apply-bar">
              <Button
                size="small"
                appearance="primary"
                style={{ flex: 1 }}
                disabled={applying || running}
                onClick={() => void handleApplySolution()}
              >
                {applying ? (
                  <>
                    <Spinner size="extra-tiny" /> {t('workshop.autorig.applying', '正在校验写回...')}
                  </>
                ) : (
                  t('workshop.rig.applyPrimary', '检验动作并写回 Mod')
                )}
              </Button>
              <Button
                size="small"
                appearance="secondary"
                onClick={() => onSwitchToManual('rigging')}
              >
                {t('workshop.ai.fineTuneShort', '精调')}
              </Button>
            </div>
          </div>
        ) : null}

        <div ref={streamEndRef} />
      </div>

      {/* Bottom Pinned Composer + On-Demand Preset Deck */}
      <div className="ws-ai-composer">
        {presetDeckOpen && messages.length > 0 ? (
          <div className="ws-ai-preset-drawer">
            <div className="ws-ai-cat-bar" role="tablist">
              {presetGroups.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  role="tab"
                  aria-selected={presetCat === g.id}
                  className="ws-ai-cat-pill"
                  data-active={presetCat === g.id ? '1' : undefined}
                  onClick={() => setPresetCat(g.id)}
                >
                  {g.label}
                </button>
              ))}
            </div>
            <div className="ws-ai-quick-grid">
              {activePresetGroup.items.map((q) => (
                <button
                  key={q.label}
                  type="button"
                  className="ws-ai-quick-btn"
                  disabled={running || !packageDir}
                  onClick={() => submitPrompt(q.prompt)}
                >
                  {q.label}
                </button>
              ))}
            </div>
          </div>
        ) : null}

        <Textarea
          size="small"
          rows={2}
          resize="none"
          placeholder={
            preferLlm
              ? t('workshop.ai.placeholder', '直接对话描述想改的效果（Enter 发送，Shift+Enter 换行）...')
              : t('workshop.ai.placeholderFast', '点下方快捷预设，或输入关键词（如：长裙加骨、油亮丝袜、扫描部件）...')
          }
          value={prompt}
          disabled={running || !packageDir}
          onChange={(_e, d) => setPrompt(d.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || !e.shiftKey)) {
              e.preventDefault();
              submitPrompt(prompt);
            }
          }}
        />
        <div className="ws-ai-composer-foot">
          {messages.length > 0 ? (
            <button
              type="button"
              className="ws-ai-preset-toggle"
              data-active={presetDeckOpen ? '1' : undefined}
              disabled={running}
              onClick={() => setPresetDeckOpen((v) => !v)}
            >
              {t('workshop.ai.presetDrawerBtn', '快捷预设')} {presetDeckOpen ? '▾' : '▴'}
            </button>
          ) : (
            <span className="ws-ai-composer-hint">
              {running
                ? t('workshop.ai.runningHint', '后台执行中，切到「手动精调」不会中断')
                : preferLlm
                  ? t('workshop.ai.hintLlm', '当前：云端 AI 多步规划')
                  : t('workshop.ai.hintFast', '当前：本地极速规划（直连 UniRig）')}
            </span>
          )}
          <Button
            size="small"
            appearance="primary"
            disabled={running || !prompt.trim() || !packageDir}
            onClick={() => submitPrompt(prompt)}
          >
            {running ? (
              <>
                <Spinner size="extra-tiny" /> {t('workshop.ai.runningShort', '执行中')}
              </>
            ) : (
              t('workshop.ai.sendShort', '发送')
            )}
          </Button>
        </div>
      </div>
    </div>
  );
}
