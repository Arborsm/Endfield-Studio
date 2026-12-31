/** Primary AI-Native Workshop Copilot panel driving auto-rigging, skirt physics, and Workshop specs. */
import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import { Button, Checkbox, Spinner, Text, Textarea } from '@fluentui/react-components';
import { StatusPill } from '../../components/StudioPrimitives';
import { call } from '../../rpc/client';
import type {
  AiRiggingStatusResult,
  AutoRigDetectResult,
  AutoRigSolveResult,
  WorkshopAiToolTraceEntry,
} from '../../rpc/schema';
import type { SkirtPreviewOptions } from '../../viewer/skirtPreview';

interface AiChatEntry {
  id: string;
  role: 'user' | 'assistant';
  text: string;
  modeUsed?: string;
  toolTrace?: WorkshopAiToolTraceEntry[];
}

export function WorkshopAiPanel({
  packageDir,
  selectedPartId,
  spec,
  solution,
  previewOptions,
  onDetectResult,
  onSolution,
  onSpecPatch,
  onPreviewOptions,
  onSwitchToManual,
  onApplied,
  onToast,
}: {
  packageDir: string;
  selectedPartId: string;
  spec: Record<string, unknown>;
  solution: AutoRigSolveResult | null;
  previewOptions: SkirtPreviewOptions;
  onDetectResult: (res: AutoRigDetectResult | null) => void;
  onSolution: (res: AutoRigSolveResult | null) => void;
  onSpecPatch: (patch: Record<string, unknown>) => void;
  onPreviewOptions: (patch: Partial<SkirtPreviewOptions>) => void;
  onSwitchToManual: (tab?: string) => void;
  onApplied: () => void;
  onToast: (msg: string, tone?: 'info' | 'success' | 'warning' | 'error') => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [prompt, setPrompt] = useState('');
  const [running, setRunning] = useState(false);
  const [applying, setApplying] = useState(false);
  const [messages, setMessages] = useState<AiChatEntry[]>([]);
  const [aiRigStatus, setAiRigStatus] = useState<AiRiggingStatusResult | null>(null);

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

  const quickIntents = [
    {
      label: t('workshop.ai.quickSkirt', '一键修复裙子绑腿 + 防穿模'),
      prompt: '自动扫描全部部件并识别绑在大腿上的裙子，生成规整裙骨链、平滑蒙皮权重与大腿防穿模胶囊，并核查预览与体检结果。',
    },
    {
      label: t('workshop.ai.quickLongSkirt', '长裙 / 礼服加骨（含小腿防穿模）'),
      prompt: '这是一个长裙/礼服模型，请扫描全部部件找出过膝或落地主裙摆（避开丝袜和腿链），按长裙模式生成多节骨链、大腿+小腿防穿模胶囊与平滑权重。',
    },
    {
      label: t('workshop.ai.quickSleeve', '宽袖摆 / 振袖 / 广袖物理'),
      prompt: '请扫描全部部件找出宽袖摆/振袖（袖子），按 sleeve 模式挂载到左右上臂/前臂，生成向下垂坠的袖摆骨链、平滑权重与躯干+手臂防穿模胶囊。',
    },
    {
      label: t('workshop.ai.quickCoat', '大衣 / 披风下摆物理'),
      prompt: '为大衣或披风下摆自动生成开放布面骨链、挺括礼服手感物理与腿部防穿模碰撞体。',
    },
    {
      label: t('workshop.ai.quickUnirig', '用本地 UniRig AI 刷权重'),
      prompt: '检查本地 UniRig AI 权重模型状态，为裙子生成规整骨链并使用 UniRig AI 刷取精细蒙皮权重（若未安装则自动回退内置几何引擎）。',
    },
    {
      label: t('workshop.ai.quickGlow', '添加霓虹流光'),
      prompt: '为当前选中部件添加霓虹彩虹流光特效预设。',
    },
    {
      label: t('workshop.ai.quickInteract', '添加 3D 鼠标拖拽互动'),
      prompt: '自动检测角色关键骨骼并添加 3D 鼠标拖拽互动点。',
    },
  ];

  const runPrompt = async (text: string) => {
    const clean = text.trim();
    if (!clean || !packageDir || running) return;
    setRunning(true);
    setPrompt('');
    const userMsg: AiChatEntry = { id: `u_${Date.now()}`, role: 'user', text: clean };
    setMessages((prev) => [...prev, userMsg]);
    try {
      const res = await call('workshop.ai.run', {
        packageDir,
        prompt: clean,
        spec,
        selectedPart: selectedPartId,
        autoApply: false,
        preferLlm: true,
      });
      if (res.autorigDetect) {
        onDetectResult(res.autorigDetect);
      }
      if (res.autorigSolution) {
        onSolution(res.autorigSolution);
      }
      if (res.specPatch) {
        onSpecPatch(res.specPatch);
      }
      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}`,
          role: 'assistant',
          text: res.reply,
          modeUsed: res.modeUsed,
          toolTrace: res.toolTrace,
        },
      ]);
    } catch (err) {
      const msg = String(err);
      setMessages((prev) => [
        ...prev,
        { id: `e_${Date.now()}`, role: 'assistant', text: `执行失败：${msg}` },
      ]);
      onToast(msg, 'error');
    } finally {
      setRunning(false);
    }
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
          onToast(
            t('workshop.autorig.applied', '已自动备份并写回 EFF Format 3 Mod（EFFSKEL v2 + EFFPHYS v5）！'),
            'success',
          );
          onApplied();
          return;
        }
        const retry = current.retryParams ?? solution.retryParams;
        const hasOuter = current.layers.some((l) => l.role === 'outer' && l.affectedVertices > 0);
        if (!retry || attempt === 2 || (attempt === 1 && !hasOuter)) {
          const details = res.motion?.reasons?.join('; ') ?? '';
          onToast(details || t('workshop.autorig.rejected', '实测动作验收未通过，已保留原 Mod 未改动'), 'warning');
          return;
        }
        current = await call('workshop.autorig.solve', {
          ...retry,
          preserveNative: attempt === 1,
        });
        onSolution(current);
      }
    } catch (err) {
      onToast(String(err), 'error');
    } finally {
      setApplying(false);
    }
  };

  const ev = solution?.evaluation;

  return (
    <div className="ws-panel-stack">
      <div className="ws-card">
        <div className="ws-card-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <strong style={{ fontSize: 13 }}>
              {t('workshop.ai.title', 'AI 原生工坊助手')}
            </strong>
            <StatusPill tone="info">{t('workshop.ai.primaryBadge', '主工作流')}</StatusPill>
          </div>
          <Button
            size="small"
            appearance="subtle"
            onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
          >
            {t('workshop.ai.manageModels', '管理本地 AI 模型')}
          </Button>
        </div>

        <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
          {t(
            'workshop.ai.subtitle',
            '直接描述你想修改的效果，AI 自动调用部件识别、程序化生骨、几何/UniRig 刷权重、跑步防穿模体检与流光/互动配置。未配置 API Key 时自动使用内置智能规划器。',
          )}
        </Text>

        {(() => {
          if (!aiRigStatus) return null;
          const readyUnirig =
            Boolean(aiRigStatus.runtime?.installed) &&
            (aiRigStatus.models ?? []).some(
              (m) => m.installed && (m.id === 'unirig-skin-v1' || m.id === 'unirig-full-v1'),
            );
          const gpuName = aiRigStatus.hardware?.gpus?.[0]?.name || '';
          const hasGpu = Boolean(aiRigStatus.hardware?.hasNvidia || aiRigStatus.hardware?.directmlCandidate);
          if (readyUnirig) {
            return (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  flexWrap: 'wrap',
                  padding: '5px 8px',
                  borderRadius: 6,
                  border: '1px solid var(--studio-border)',
                  background: 'var(--studio-card-subtle)',
                }}
              >
                <StatusPill tone="success">
                  {t('workshop.autorig.aiReadyBadge', 'UniRig GPU 优先')}
                </StatusPill>
                <Text size={100} style={{ color: 'var(--studio-text-muted)' }}>
                  {t(
                    'workshop.autorig.aiReadyHint',
                    '已检测到本机 UniRig 运行时（{{device}}），将优先使用神经网络刷权重。',
                    { device: gpuName || aiRigStatus.runtime.backend || 'GPU' },
                  )}
                </Text>
              </div>
            );
          }
          if (hasGpu) {
            return (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  flexWrap: 'wrap',
                  padding: '7px 9px',
                  borderRadius: 6,
                  border: '1px solid var(--studio-warning-border, rgba(245, 158, 11, 0.45))',
                  background: 'var(--studio-warning-bg, rgba(245, 158, 11, 0.08))',
                }}
              >
                <Text size={100} style={{ flex: 1, minWidth: 180 }}>
                  {t(
                    'workshop.autorig.downloadGpuHint',
                    '检测到可用显卡（{{gpu}}），但本地 UniRig 权重尚未下载，当前暂用 CPU 几何引擎。下载后将自动优先启用 GPU 神经网络蒙皮。',
                    {
                      gpu: gpuName
                        ? `${gpuName}${aiRigStatus.hardware.vramGb ? ` · ${aiRigStatus.hardware.vramGb}GB` : ''}`
                        : aiRigStatus.hardware.recommendedBackend.toUpperCase(),
                    },
                  )}
                </Text>
                <Button
                  size="small"
                  appearance="primary"
                  onClick={() => void navigate({ to: '/deps', search: { tab: 'models' } as never })}
                >
                  {t('workshop.autorig.downloadAiBtn', '前往下载 UniRig →')}
                </Button>
              </div>
            );
          }
          return null;
        })()}

        {/* Quick one-click intent chips */}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
          {quickIntents.map((q) => (
            <button
              key={q.label}
              type="button"
              disabled={running || !packageDir}
              onClick={() => void runPrompt(q.prompt)}
              style={{
                fontSize: 11,
                padding: '4px 8px',
                borderRadius: 999,
                border: '1px solid var(--studio-border-strong)',
                background: 'var(--studio-card-subtle)',
                color: 'var(--studio-text)',
                cursor: running ? 'wait' : 'pointer',
              }}
            >
              {q.label}
            </button>
          ))}
        </div>

        {/* Prompt box */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <Textarea
            size="small"
            rows={2}
            placeholder={t(
              'workshop.ai.placeholder',
              '例如：把裙子改成自然飘动，保留短裤不动，跑起来别穿腿...',
            )}
            value={prompt}
            disabled={running}
            onChange={(_e, d) => setPrompt(d.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || !e.shiftKey)) {
                e.preventDefault();
                void runPrompt(prompt);
              }
            }}
          />
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
            <Button
              size="small"
              appearance="subtle"
              onClick={() => onSwitchToManual('physics')}
            >
              {t('workshop.ai.openManual', '切换手动精调 →')}
            </Button>
            <Button
              size="small"
              appearance="primary"
              disabled={running || !prompt.trim() || !packageDir}
              onClick={() => void runPrompt(prompt)}
            >
              {running ? (
                <>
                  <Spinner size="extra-small" /> {t('workshop.ai.running', 'AI 执行中...')}
                </>
              ) : (
                t('workshop.ai.send', '执行 AI 制作')
              )}
            </Button>
          </div>
        </div>
      </div>

      {/* Live Auto-Rig Preview & Quality Scorecard */}
      {solution && ev ? (
        <div className="ws-card">
          <div className="ws-card-head">
            <strong style={{ fontSize: 12.5 }}>
              {t('workshop.ai.previewCard', '当前自动布料预览与体检')}
            </strong>
            <StatusPill tone={ev.grade === 'pass' ? 'success' : ev.grade === 'warn' ? 'warning' : 'error'}>
              {ev.grade.toUpperCase()} · {solution.rig.bones.length} 骨 / {solution.colliders.length} 胶囊
            </StatusPill>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6, fontSize: 11 }}>
            <div className="ws-sub-item" style={{ padding: '5px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricLeg', '残留腿骨')}</div>
              <strong>{(ev.residualLegWeightMean * 100).toFixed(1)}%</strong>
            </div>
            <div className="ws-sub-item" style={{ padding: '5px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricSmooth', '边跳变 P95')}</div>
              <strong>{ev.weightSmoothnessP95Delta.toFixed(2)}</strong>
            </div>
            <div className="ws-sub-item" style={{ padding: '5px 8px' }}>
              <div style={{ opacity: 0.7 }}>{t('workshop.autorig.metricPen', '跑步穿透')}</div>
              <strong>{ev.runningSimulation.maxPenetrationMm.toFixed(1)} mm</strong>
            </div>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            <Checkbox
              checked={previewOptions.showBones}
              onChange={(_e, d) => onPreviewOptions({ showBones: Boolean(d.checked) })}
              label={t('workshop.autorig.visBones', '骨链')}
            />
            <Checkbox
              checked={previewOptions.showColliders}
              onChange={(_e, d) => onPreviewOptions({ showColliders: Boolean(d.checked) })}
              label={t('workshop.autorig.visColliders', '碰撞胶囊')}
            />
            <Checkbox
              checked={previewOptions.showHeatmap}
              onChange={(_e, d) => onPreviewOptions({ showHeatmap: Boolean(d.checked) })}
              label={t('workshop.autorig.visHeatmap', '权重热力图')}
            />
            <Checkbox
              checked={previewOptions.simulatePhysics}
              onChange={(_e, d) => onPreviewOptions({ simulatePhysics: Boolean(d.checked) })}
              label={t('workshop.autorig.visSim', '动态摆动')}
            />
          </div>

          <div style={{ display: 'flex', gap: 6 }}>
            <Button
              size="small"
              appearance="primary"
              style={{ flex: 1 }}
              disabled={applying}
              onClick={() => void handleApplySolution()}
            >
              {applying ? (
                <>
                  <Spinner size="extra-small" /> {t('workshop.autorig.applying', '正在编包写回...')}
                </>
              ) : (
                t('workshop.autorig.applyBtn', '应用到 Mod（自动备份）')
              )}
            </Button>
            <Button
              size="small"
              appearance="secondary"
              onClick={() => onSwitchToManual('physics')}
            >
              {t('workshop.ai.fineTune', '参数微调')}
            </Button>
          </div>
        </div>
      ) : null}

      {/* Conversation & Tool Trace */}
      {messages.length > 0 ? (
        <div className="ws-card" style={{ gap: 8 }}>
          <strong style={{ fontSize: 12 }}>{t('workshop.ai.traceTitle', 'AI 执行记录与工具轨迹')}</strong>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 340, overflowY: 'auto' }}>
            {messages.map((m) => (
              <div
                key={m.id}
                className="ws-sub-item"
                style={{
                  padding: '8px 10px',
                  borderLeft: m.role === 'user' ? '3px solid var(--studio-accent, #f59e0b)' : '3px solid #38bdf8',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 11, opacity: 0.78 }}>
                  <strong>{m.role === 'user' ? t('workshop.ai.you', '你') : 'AI 工坊'}</strong>
                  {m.modeUsed ? <code>{m.modeUsed}</code> : null}
                </div>
                {m.toolTrace?.length ? (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                    {m.toolTrace.map((tr, i) => (
                      <div
                        key={i}
                        style={{
                          fontSize: 10.5,
                          padding: '3px 6px',
                          borderRadius: 5,
                          background: 'var(--studio-card-subtle)',
                          display: 'flex',
                          justifyContent: 'space-between',
                          gap: 6,
                        }}
                      >
                        <span>
                          <strong>{tr.tool}</strong>: {tr.summary}
                        </span>
                        <span style={{ opacity: 0.65, whiteSpace: 'nowrap' }}>{Math.round(tr.elapsedMs)}ms</span>
                      </div>
                    ))}
                  </div>
                ) : null}
                <div style={{ fontSize: 11.5, whiteSpace: 'pre-wrap', lineHeight: 1.48 }}>{m.text}</div>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
