/**
 * Conversion workspace: Full PySide6 3-card deck parity (arbitrary folder/archive
 * selection & dropzone, inspect + character strip, Essential + Advanced options,
 * full-height Execution Deck with 8-stage timeline & stretched mini log) + left EFMI browser.
 */
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from '@tanstack/react-router';
import {
  Button,
  Drawer,
  DrawerBody,
  DrawerHeader,
  DrawerHeaderTitle,
  makeStyles,
} from '@fluentui/react-components';
import { AiDiagnoseDrawer } from '../../components/AiDiagnoseDrawer';
import { LogsIcon } from '../../components/Icons';
import {
  PageContainer,
  PageHeader,
  StatusPill,
} from '../../components/StudioPrimitives';
import { EfmiModBrowserCard } from './EfmiModBrowserCard';
import { ProfileEditor } from './ProfileEditor';
import { openWorkspaceLocalPath, useWorkspaceController } from './useWorkspaceController';
import { WorkspaceExecDeck } from './WorkspaceExecDeck';
import { WorkspaceOptionsCard } from './WorkspaceOptionsCard';
import { WorkspaceSourceCard } from './WorkspaceSourceCard';

const useStyles = makeStyles({
  layout: {
    display: 'grid',
    gridTemplateColumns: '276px minmax(0, 1fr)',
    gap: '14px',
    flex: 1,
    minHeight: 0,
    alignItems: 'stretch',
  },
  deck: {
    display: 'flex',
    flexDirection: 'column',
    gap: '12px',
    minWidth: 0,
    minHeight: 0,
    height: '100%',
  },
});

export function WorkspacePage() {
  const styles = useStyles();
  const { t } = useTranslation();
  const navigate = useNavigate();
  const ctl = useWorkspaceController();
  const [aiDiagnoseOpen, setAiDiagnoseOpen] = useState(false);

  return (
    <PageContainer fullHeight>
      <PageHeader
        title={t('nav.workspace')}
        actions={
          <>
            <StatusPill
              tone={
                !ctl.envReady
                  ? 'neutral'
                  : ctl.envReady.ready === ctl.envReady.total
                    ? 'success'
                    : 'warning'
              }
              onClick={() => void navigate({ to: '/deps' })}
              title={t('workspace.envPillHint', '点击打开依赖管理')}
            >
              {!ctl.envReady
                ? t('home.checking', '检查中…')
                : ctl.envReady.ready === ctl.envReady.total
                  ? t('home.allReady', '环境就绪')
                  : t('workspace.envPartial', '依赖 {{ready}}/{{total}}', {
                      ready: ctl.envReady.ready,
                      total: ctl.envReady.total,
                    })}
            </StatusPill>
            <Button
              size="small"
              disabled={!ctl.selectedMod}
              onClick={() => setAiDiagnoseOpen(true)}
            >
              {t('ai.drawer.triggerBtn', 'AI 诊断与补充解析')}
            </Button>
            <Button
              size="small"
              icon={<LogsIcon size={14} />}
              onClick={() => void navigate({ to: '/logs' })}
            >
              {t('nav.logs')}
            </Button>
          </>
        }
      />

      <div className={styles.layout}>
        <EfmiModBrowserCard
          scanDir={ctl.scanDir}
          scanning={ctl.scanning}
          filteredMods={ctl.filteredMods}
          selectedMod={ctl.selectedMod}
          modFilter={ctl.modFilter}
          onChangeModFilter={ctl.setModFilter}
          onSelectMod={ctl.selectMod}
          onPickScanRootDir={() => void ctl.pickScanRootDir()}
          onDetectScanDirs={() => void ctl.detectScanDirs()}
          onRefresh={() => ctl.scan()}
          onOpenDir={(p) => void openWorkspaceLocalPath(p)}
        />

        <div className={styles.deck}>
          <WorkspaceSourceCard
            modPathInput={ctl.modPathInput}
            onChangeModPathInput={ctl.setModPathInput}
            selectedMod={ctl.selectedMod}
            inspecting={ctl.inspecting}
            inspect={ctl.inspect}
            notice={ctl.notice}
            chars={ctl.chars}
            activeChar={ctl.activeChar}
            selectedCharacter={ctl.options.character}
            onChangeCharacter={(next) =>
              ctl.setOptions((o) => ({ ...o, character: next }))
            }
            onLoadPath={(p) => void ctl.handlePickedPaths([p])}
            onPickFolder={() => void ctl.pickModFolder()}
            onPickArchive={() => void ctl.pickModArchive()}
            onAddToQueue={() => void ctl.addToQueue()}
            onOpenProfile={() => ctl.setProfileOpen(true)}
          />

          <WorkspaceOptionsCard
            options={ctl.options}
            settings={ctl.settings}
            onPatchOptions={(patch) => ctl.setOptions((o) => ({ ...o, ...patch }))}
            onDetectInstall={() => void ctl.probeEnvironment(true)}
            onPickDirectory={(title, initialDir, onPicked) =>
              void ctl.pickFieldDirectory(title, initialDir, onPicked)
            }
            onOpenDir={(p) => void openWorkspaceLocalPath(p)}
          />

          <WorkspaceExecDeck
            canConvert={Boolean(ctl.selectedMod && !ctl.inspecting && ctl.inspect?.ok)}
            convertJob={ctl.convertJob}
            jobLogs={ctl.jobLogs}
            physicsMode={ctl.options.physics}
            installDir={ctl.options.installDir}
            onStartConvert={() => void ctl.startConvert()}
            onCancelConvert={() => void ctl.cancelConvert()}
            onOpenDir={(p) => void openWorkspaceLocalPath(p)}
            onOpenViewer={ctl.openViewerAt}
          />
        </div>
      </div>

      <Drawer
        type="overlay"
        size="medium"
        open={ctl.profileOpen}
        onOpenChange={(_ev, d) => ctl.setProfileOpen(d.open)}
      >
        <DrawerHeader>
          <DrawerHeaderTitle>{t('workspace.profile', 'Profile')}</DrawerHeaderTitle>
        </DrawerHeader>
        <DrawerBody>
          {ctl.inspect?.ok ? (
            <ProfileEditor
              inspect={ctl.inspect}
              onSave={(p) => void ctl.saveProfile(p)}
              onCancel={() => ctl.setProfileOpen(false)}
            />
          ) : null}
        </DrawerBody>
      </Drawer>

      <AiDiagnoseDrawer
        open={aiDiagnoseOpen}
        onClose={() => setAiDiagnoseOpen(false)}
        modDir={ctl.selectedMod || ctl.modPathInput || ''}
        modName={ctl.selectedMod ? ctl.selectedMod.split(/[\\/]/).pop() : undefined}
        character={ctl.options.character || ctl.inspect?.detected_character || undefined}
        onSavedAndRetry={() => void ctl.startConvert()}
      />
    </PageContainer>
  );
}
