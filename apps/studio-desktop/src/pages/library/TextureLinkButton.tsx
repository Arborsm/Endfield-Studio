import { useState } from 'react';
import {
  Button,
  Dialog,
  DialogActions,
  DialogBody,
  DialogContent,
  DialogSurface,
  DialogTitle,
  Select,
  Spinner,
} from '@fluentui/react-components';
import { call } from '../../rpc/client';
import type { TexturePackage } from '../../rpc/schema';

export function TextureLinkButton({ model }: { model: string }) {
  const [open, show] = useState(false);
  const [busy, wait] = useState(false);
  const [error, fail] = useState('');
  const [packages, setPackages] = useState<TexturePackage[]>([]);
  const [choice, select] = useState('');
  const existing = packages.find((p) => p.linkedModel === model);
  async function inspect() {
    show(true);
    wait(true);
    fail('');
    select('');
    setPackages([]);
    try {
      const list = await call('textures.list');
      setPackages(
        list.packages.filter(
          (p) => p.active !== null && !p.error && (!p.linkedModel || p.linkedModel === model),
        ),
      );
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  async function save() {
    wait(true);
    fail('');
    try {
      await call('textures.package', { id: existing?.id || choice, model: existing ? '' : model });
      show(false);
    } catch (e) {
      fail(String(e));
    } finally {
      wait(false);
    }
  }
  return (
    <>
      <button type="button" className="lib-head-btn" onClick={inspect}>
        贴图联动
      </button>
      <Dialog
        open={open}
        onOpenChange={(_, data) => {
          if (!busy) show(data.open);
        }}
      >
        <DialogSurface>
          <DialogBody>
            <DialogTitle>贴图联动 · {model}</DialogTitle>
            <DialogContent>
              {busy ? (
                <Spinner />
              ) : existing ? (
                <p>
                  已关联 {existing.name} · {existing.id}。解除后两个包保留当前状态。
                </p>
              ) : packages.length ? (
                <>
                  <p>从模组库或贴图页启停时一起切换。创建关联不会立即移动文件。</p>
                  <Select
                    aria-label="关联贴图包"
                    value={choice}
                    onChange={(_, data) => select(data.value)}
                  >
                    <option value="">选择贴图包</option>
                    {packages.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name} · {p.id} · {p.active ? '已启用' : '已停用'}
                      </option>
                    ))}
                  </Select>
                </>
              ) : (
                !error && <p>没有可关联的贴图包，请先在贴图页发布或导入。</p>
              )}
              {error && <p role="alert">{error}</p>}
            </DialogContent>
            <DialogActions>
              <Button disabled={busy} onClick={() => show(false)}>
                取消
              </Button>
              <Button appearance="primary" disabled={busy || (!choice && !existing)} onClick={save}>
                {existing ? '解除关联' : '确认关联'}
              </Button>
            </DialogActions>
          </DialogBody>
        </DialogSurface>
      </Dialog>
    </>
  );
}
