/**
 * Native file/folder dialogs for the shell.
 *
 * Windows keeps using the Python backend (`app.pick*` -> WinForms through
 * PowerShell), which is the shipped, verified path there. On Linux and macOS
 * the Tauri dialog plugin is used instead: the backend's dialog helper (zenity
 * via GTK4) is not reliable next to the app's own WebKitGTK/GTK3 process, while
 * the plugin runs a native chooser on the same connection as the window.
 *
 * The picker shape returned here matches the JSON-RPC methods exactly, so the
 * transport switch stays invisible to pages.
 */
import { open, save } from '@tauri-apps/plugin-dialog';

export interface PickerOptions {
  title?: string;
  initialDir?: string;
  filter?: string;
  multiple?: boolean;
  defaultFileName?: string;
  fileName?: string;
}

export interface PickedFiles {
  path: string;
  paths?: string[];
}

export interface DialogFilter {
  name: string;
  extensions: string[];
}

const IS_WINDOWS = typeof navigator !== 'undefined' && /Windows/i.test(navigator.userAgent);

/** True when the Tauri dialog plugin should serve `app.pick*` calls. */
export const NATIVE_PICKERS =
  typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window && !IS_WINDOWS;

/**
 * Convert the backend's Windows filter spec
 * (`"Images (*.png;*.jpg)|*.png;*.jpg|All files (*.*)|*.*"`) into plugin
 * filters. `*.*` is dropped: the plugin always offers an "all files" entry.
 */
export function convertFilterSpec(spec?: string): DialogFilter[] {
  if (!spec) {
    return [];
  }
  const parts = spec.split('|');
  const filters: DialogFilter[] = [];
  for (let index = 0; index + 1 < parts.length; index += 2) {
    const name = parts[index].trim() || 'Files';
    const extensions = parts[index + 1]
      .split(';')
      .map((item) => item.trim())
      .filter((item) => item.length > 0 && item !== '*.*' && item !== '*')
      .map((item) => item.replace(/^\*\./, '').replace(/^\./, ''));
    if (extensions.length > 0) {
      filters.push({ name, extensions });
    }
  }
  return filters;
}

/** Join a directory (either separator style) with a file name. */
export function composeDefaultPath(directory?: string, name?: string): string | undefined {
  if (!directory) {
    return name || undefined;
  }
  if (!name) {
    return directory;
  }
  const separator = directory.includes('\\') && !directory.includes('/') ? '\\' : '/';
  return directory.endsWith(separator)
    ? `${directory}${name}`
    : `${directory}${separator}${name}`;
}

export async function pickDirectory(options: PickerOptions): Promise<PickedFiles> {
  const picked = await open({
    directory: true,
    multiple: Boolean(options.multiple),
    title: options.title,
    defaultPath: options.initialDir,
  });
  const paths: string[] = Array.isArray(picked)
    ? picked.filter((item): item is string => typeof item === 'string')
    : typeof picked === 'string'
      ? [picked]
      : [];
  return { path: paths[0] ?? '', paths };
}

/**
 * Multi-select directory picker backed by Tauri's native OS dialog (IFileOpenDialog
 * with FOS_PICKFOLDERS | FOS_ALLOWMULTISELECT on Windows, native chooser on Linux/macOS).
 */
export async function pickDirectoriesMulti(options: PickerOptions): Promise<string[]> {
  if (typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window) {
    try {
      const res = await pickDirectory({ ...options, multiple: true });
      return res.paths ?? (res.path ? [res.path] : []);
    } catch {
      // Fall through to caller's RPC fallback.
    }
  }
  return [];
}

export async function pickFile(options: PickerOptions): Promise<PickedFiles> {
  const picked = await open({
    directory: false,
    multiple: Boolean(options.multiple),
    title: options.title,
    defaultPath: options.initialDir,
    filters: convertFilterSpec(options.filter),
  });
  const paths: string[] = Array.isArray(picked)
    ? picked.filter((item): item is string => typeof item === 'string')
    : typeof picked === 'string'
      ? [picked]
      : [];
  return { path: paths[0] ?? '', paths };
}

export async function pickSaveFile(options: PickerOptions): Promise<{ path: string }> {
  const name = options.defaultFileName || options.fileName || '';
  const picked = await save({
    title: options.title,
    defaultPath: composeDefaultPath(options.initialDir, name),
    filters: convertFilterSpec(options.filter),
  });
  return { path: typeof picked === 'string' ? picked : '' };
}
