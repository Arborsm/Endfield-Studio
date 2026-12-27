/** Brand SVG icons from @lobehub/icons-static-svg (zero-dependency static assets). */
import claudeSvg from '@lobehub/icons-static-svg/icons/claude-color.svg';
import deepseekSvg from '@lobehub/icons-static-svg/icons/deepseek-color.svg';
import fireworksSvg from '@lobehub/icons-static-svg/icons/fireworks-color.svg';
import geminiSvg from '@lobehub/icons-static-svg/icons/gemini-color.svg';
import groqSvg from '@lobehub/icons-static-svg/icons/groq.svg';
import kimiSvg from '@lobehub/icons-static-svg/icons/kimi-color.svg';
import minimaxSvg from '@lobehub/icons-static-svg/icons/minimax-color.svg';
import mistralSvg from '@lobehub/icons-static-svg/icons/mistral-color.svg';
import ollamaSvg from '@lobehub/icons-static-svg/icons/ollama.svg';
import openaiSvg from '@lobehub/icons-static-svg/icons/openai.svg';
import openrouterSvg from '@lobehub/icons-static-svg/icons/openrouter-color.svg';
import qwenSvg from '@lobehub/icons-static-svg/icons/qwen-color.svg';
import siliconcloudSvg from '@lobehub/icons-static-svg/icons/siliconcloud-color.svg';
import togetherSvg from '@lobehub/icons-static-svg/icons/together-color.svg';
import xaiSvg from '@lobehub/icons-static-svg/icons/xai.svg';
import zhipuSvg from '@lobehub/icons-static-svg/icons/zhipu-color.svg';

const ICON_MAP: Record<string, { src: string; mono?: boolean }> = {
  deepseek: { src: deepseekSvg },
  openai: { src: openaiSvg, mono: true },
  claude: { src: claudeSvg },
  anthropic: { src: claudeSvg },
  gemini: { src: geminiSvg },
  google: { src: geminiSvg },
  openrouter: { src: openrouterSvg },
  qwen: { src: qwenSvg },
  dashscope: { src: qwenSvg },
  kimi: { src: kimiSvg },
  moonshot: { src: kimiSvg },
  siliconcloud: { src: siliconcloudSvg },
  siliconflow: { src: siliconcloudSvg },
  zhipu: { src: zhipuSvg },
  xai: { src: xaiSvg, mono: true },
  groq: { src: groqSvg, mono: true },
  mistral: { src: mistralSvg },
  minimax: { src: minimaxSvg },
  together: { src: togetherSvg },
  fireworks: { src: fireworksSvg },
  ollama: { src: ollamaSvg, mono: true },
};

export function AiProviderIcon({
  icon,
  name,
  size = 20,
}: {
  icon: string;
  name?: string;
  size?: number;
}) {
  const entry = ICON_MAP[icon.toLowerCase()];
  if (!entry) {
    const glyph = (name || icon || 'AI').slice(0, 2).toUpperCase();
    return (
      <span
        style={{
          width: size + 6,
          height: size + 6,
          borderRadius: 6,
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          fontSize: Math.max(9, Math.round(size * 0.48)),
          fontWeight: 700,
          backgroundColor: 'var(--studio-accent-soft, rgba(128,128,128,0.16))',
          color: 'var(--studio-accent, var(--studio-text))',
          flexShrink: 0,
        }}
      >
        {glyph}
      </span>
    );
  }
  return (
    <span
      style={{
        width: size + 6,
        height: size + 6,
        borderRadius: 6,
        display: 'inline-flex',
        alignItems: 'center',
        justifyContent: 'center',
        backgroundColor: entry.mono ? 'rgba(255,255,255,0.88)' : 'var(--studio-card-subtle)',
        border: '1px solid var(--studio-border)',
        flexShrink: 0,
      }}
    >
      <img
        src={entry.src}
        alt={name || icon}
        width={size - 2}
        height={size - 2}
        style={{ display: 'block', objectFit: 'contain' }}
      />
    </span>
  );
}
