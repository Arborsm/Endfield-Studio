//! Explorer cannot drop files into a higher-integrity WebView2 window.
//! When Studio inherits UAC split-token elevation (for example from an
//! elevated terminal or installer) while the user's Explorer shell runs at a
//! lower integrity level under the same user account, relaunch Studio using
//! Explorer's real non-elevated login token before creating either the window
//! or the Python sidecar.
//!
//! Systems with UAC disabled or using an unsplit Administrator account run
//! Explorer at High integrity as well, so drag-and-drop already works and we
//! intentionally leave the process untouched instead of synthesizing a
//! restrictive SAFER token that can break ACL access to user files.
use std::ffi::OsStr;
use std::mem::size_of;
use std::os::windows::ffi::OsStrExt;
use windows::{
    core::{Error, Interface, Owned, Result, BSTR, HSTRING, PCWSTR, PWSTR},
    Win32::{
        Foundation::{
            ERROR_ELEVATION_REQUIRED, ERROR_INSUFFICIENT_BUFFER, ERROR_INVALID_DATA, HANDLE, LUID,
        },
        Security::{
            AdjustTokenPrivileges, DuplicateTokenEx, EqualSid, GetSidSubAuthority,
            GetSidSubAuthorityCount, GetTokenInformation, LookupPrivilegeValueW,
            SecurityImpersonation, TokenElevationType, TokenElevationTypeFull, TokenIntegrityLevel,
            TokenPrimary, TokenUser, LUID_AND_ATTRIBUTES, PSID, SE_IMPERSONATE_NAME,
            SE_PRIVILEGE_ENABLED, TOKEN_ADJUST_DEFAULT, TOKEN_ADJUST_PRIVILEGES,
            TOKEN_ADJUST_SESSIONID, TOKEN_ASSIGN_PRIMARY, TOKEN_DUPLICATE, TOKEN_ELEVATION_TYPE,
            TOKEN_INFORMATION_CLASS, TOKEN_MANDATORY_LABEL, TOKEN_PRIVILEGES, TOKEN_QUERY,
            TOKEN_USER,
        },
        System::{
            Com::{
                CoCreateInstance, CoInitializeEx, CoUninitialize, IDispatch, IServiceProvider,
                CLSCTX_LOCAL_SERVER, COINIT_APARTMENTTHREADED,
            },
            Environment::GetCommandLineW,
            Threading::{
                CreateProcessWithTokenW, GetCurrentProcess, GetExitCodeProcess, OpenProcess,
                OpenProcessToken, WaitForSingleObject, CREATE_PROCESS_LOGON_FLAGS,
                CREATE_UNICODE_ENVIRONMENT, INFINITE, PROCESS_INFORMATION,
                PROCESS_QUERY_LIMITED_INFORMATION, STARTUPINFOW,
            },
            Variant::VARIANT,
        },
        UI::{
            Shell::{
                IShellBrowser, IShellDispatch2, IShellFolderViewDual, IShellWindows,
                SID_STopLevelBrowser, ShellWindows, CSIDL_DESKTOP, SVGIO_BACKGROUND, SWC_DESKTOP,
                SWFO_NEEDDISPATCH,
            },
            WindowsAndMessaging::{GetShellWindow, GetWindowThreadProcessId, SW_SHOWNORMAL},
        },
    },
};

// Mandatory integrity SIDs have the form S-1-16-<level>.
const MEDIUM_INTEGRITY_RID: u32 = 0x2000;
const KEEP_ELEVATED_ENV: &str = "ENDFIELD_STUDIO_KEEP_ELEVATED";
const DEELEVATED_GUARD_ENV: &str = "_ENDFIELD_STUDIO_DEELEVATED";
const KEEP_ELEVATED_ARG: &str = "--keep-elevated";
const DEELEVATED_GUARD_ARG: &str = "--deelevated";

fn is_truthy_env(value: Option<&str>) -> bool {
    matches!(
        value.map(str::trim).map(str::to_ascii_lowercase).as_deref(),
        Some("1" | "true" | "yes" | "on")
    )
}

fn should_skip_deelevation(
    keep_elevated_env: Option<&str>,
    deelevated_guard_env: Option<&str>,
    args: &[String],
) -> bool {
    is_truthy_env(keep_elevated_env)
        || is_truthy_env(deelevated_guard_env)
        || args
            .iter()
            .any(|arg| arg == KEEP_ELEVATED_ARG || arg == DEELEVATED_GUARD_ARG)
}

fn should_deelevate(
    elevation_is_full_split: bool,
    current_rid: u32,
    shell_rid: u32,
    same_user: bool,
) -> bool {
    elevation_is_full_split
        && current_rid > MEDIUM_INTEGRITY_RID
        && shell_rid < current_rid
        && same_user
}

/// Extract everything after the argv[0] program token in a Windows command line
/// so it can be forwarded as the `vArgs` parameter of `IShellDispatch2::ShellExecute`.
fn extract_command_args(cmdline: &str) -> String {
    let trimmed = cmdline.trim_start();
    if trimmed.is_empty() {
        return String::new();
    }
    let rest = if let Some(after_open) = trimmed.strip_prefix('"') {
        match after_open.find('"') {
            Some(end) => &after_open[end + 1..],
            None => "",
        }
    } else {
        match trimmed.find(char::is_whitespace) {
            Some(ws) => &trimmed[ws..],
            None => "",
        }
    };
    rest.trim_start().to_string()
}

/// Append `--deelevated` to a full Windows command line so the child process
/// can never re-enter de-elevation even when environment variables are not
/// inherited (as with `CreateProcessWithTokenW(..., None, ...)` or Explorer).
fn append_guard_to_cmdline(cmdline: &str) -> String {
    let trimmed = cmdline.trim_end();
    if trimmed.is_empty() {
        DEELEVATED_GUARD_ARG.to_string()
    } else {
        format!("{trimmed} {DEELEVATED_GUARD_ARG}")
    }
}

/// Append `--deelevated` to a ShellExecute argument string.
fn append_guard_to_args(args: &str) -> String {
    let trimmed = args.trim();
    if trimmed.is_empty() {
        DEELEVATED_GUARD_ARG.to_string()
    } else {
        format!("{trimmed} {DEELEVATED_GUARD_ARG}")
    }
}

fn is_elevation_required_error(err: &Error) -> bool {
    err.code() == ERROR_ELEVATION_REQUIRED.to_hresult()
}

fn to_wide_null(s: &OsStr) -> Vec<u16> {
    s.encode_wide().chain(std::iter::once(0)).collect()
}

unsafe fn query_token_info(token: HANDLE, class: TOKEN_INFORMATION_CLASS) -> Result<Vec<u8>> {
    let mut len = 0u32;
    let probe = GetTokenInformation(token, class, None, 0, &mut len);
    if probe.is_ok() {
        return Ok(Vec::new());
    }
    let err = probe.unwrap_err();
    if err.code() != ERROR_INSUFFICIENT_BUFFER.to_hresult() || len == 0 {
        return Err(err);
    }
    let mut buf = vec![0u8; len as usize];
    GetTokenInformation(token, class, Some(buf.as_mut_ptr().cast()), len, &mut len)?;
    buf.truncate(len as usize);
    Ok(buf)
}

unsafe fn token_elevation_is_full(token: HANDLE) -> Result<bool> {
    let mut kind = TOKEN_ELEVATION_TYPE::default();
    let mut len = 0u32;
    GetTokenInformation(
        token,
        TokenElevationType,
        Some(std::ptr::addr_of_mut!(kind).cast()),
        size_of::<TOKEN_ELEVATION_TYPE>() as u32,
        &mut len,
    )?;
    Ok(kind == TokenElevationTypeFull)
}

unsafe fn token_integrity_rid(token: HANDLE) -> Result<u32> {
    let buf = query_token_info(token, TokenIntegrityLevel)?;
    if buf.len() < size_of::<TOKEN_MANDATORY_LABEL>() {
        return Err(Error::from(ERROR_INVALID_DATA));
    }
    let label = &*(buf.as_ptr().cast::<TOKEN_MANDATORY_LABEL>());
    let count = *GetSidSubAuthorityCount(label.Label.Sid);
    if count == 0 {
        return Err(Error::from(ERROR_INVALID_DATA));
    }
    Ok(*GetSidSubAuthority(label.Label.Sid, u32::from(count - 1)))
}

unsafe fn token_user_sid(token: HANDLE) -> Result<(Vec<u8>, PSID)> {
    let buf = query_token_info(token, TokenUser)?;
    if buf.len() < size_of::<TOKEN_USER>() {
        return Err(Error::from(ERROR_INVALID_DATA));
    }
    let user = &*(buf.as_ptr().cast::<TOKEN_USER>());
    let sid = user.User.Sid;
    Ok((buf, sid))
}

unsafe fn enable_impersonate_privilege(token: HANDLE) -> Result<()> {
    let mut luid = LUID::default();
    LookupPrivilegeValueW(PCWSTR::null(), SE_IMPERSONATE_NAME, &mut luid)?;
    let tp = TOKEN_PRIVILEGES {
        PrivilegeCount: 1,
        Privileges: [LUID_AND_ATTRIBUTES {
            Luid: luid,
            Attributes: SE_PRIVILEGE_ENABLED,
        }],
    };
    AdjustTokenPrivileges(token, false, Some(&tp), 0, None, None)
}

unsafe fn launch_with_shell_token(
    shell_token: HANDLE,
    exe: &HSTRING,
    cwd: Option<&[u16]>,
) -> Result<PROCESS_INFORMATION> {
    let mut primary = HANDLE::default();
    DuplicateTokenEx(
        shell_token,
        TOKEN_ASSIGN_PRIMARY
            | TOKEN_DUPLICATE
            | TOKEN_QUERY
            | TOKEN_ADJUST_DEFAULT
            | TOKEN_ADJUST_SESSIONID,
        None,
        SecurityImpersonation,
        TokenPrimary,
        &mut primary,
    )?;
    let primary = Owned::new(primary);

    let full_cmd = GetCommandLineW().to_string().unwrap_or_default();
    let guarded_cmd = append_guard_to_cmdline(&full_cmd);
    let mut command: Vec<u16> = guarded_cmd
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect();
    let startup = STARTUPINFOW {
        cb: size_of::<STARTUPINFOW>() as u32,
        ..Default::default()
    };
    let mut info = PROCESS_INFORMATION::default();
    let cwd_ptr = cwd
        .map(|buf| PCWSTR(buf.as_ptr()))
        .unwrap_or_else(PCWSTR::null);

    std::env::set_var(DEELEVATED_GUARD_ENV, "1");
    let launched = CreateProcessWithTokenW(
        *primary,
        CREATE_PROCESS_LOGON_FLAGS(0),
        exe,
        Some(PWSTR(command.as_mut_ptr())),
        CREATE_UNICODE_ENVIRONMENT,
        None,
        cwd_ptr,
        &startup,
        &mut info,
    );
    if launched.is_err() {
        std::env::remove_var(DEELEVATED_GUARD_ENV);
    }
    launched?;
    Ok(info)
}

struct ComGuard(bool);
impl Drop for ComGuard {
    fn drop(&mut self) {
        if self.0 {
            unsafe { CoUninitialize() };
        }
    }
}

/// Fallback when Secondary Logon (`seclogon`) is disabled so
/// `CreateProcessWithTokenW` fails: ask Explorer itself to spawn Studio via
/// `IShellDispatch2::ShellExecute`.
unsafe fn launch_via_explorer_shell(exe: &HSTRING, cwd: Option<&OsStr>) -> Result<()> {
    let hr = CoInitializeEx(None, COINIT_APARTMENTTHREADED);
    let _com = ComGuard(hr.is_ok());

    let shell_windows: IShellWindows = CoCreateInstance(&ShellWindows, None, CLSCTX_LOCAL_SERVER)?;
    let mut hwnd = 0i32;
    let desktop_dispatch: IDispatch = shell_windows.FindWindowSW(
        &VARIANT::from(CSIDL_DESKTOP as i32),
        &VARIANT::default(),
        SWC_DESKTOP,
        &mut hwnd,
        SWFO_NEEDDISPATCH,
    )?;
    let service_provider: IServiceProvider = desktop_dispatch.cast()?;
    let browser: IShellBrowser = service_provider.QueryService(&SID_STopLevelBrowser)?;
    let view = browser.QueryActiveShellView()?;
    let bg_dispatch: IDispatch = view.GetItemObject(SVGIO_BACKGROUND)?;
    let folder_view: IShellFolderViewDual = bg_dispatch.cast()?;
    let app_dispatch = folder_view.Application()?;
    let shell_dispatch: IShellDispatch2 = app_dispatch.cast()?;

    let full_cmd = GetCommandLineW().to_string().unwrap_or_default();
    let args = append_guard_to_args(&extract_command_args(&full_cmd));
    let dir_str = cwd.and_then(|s| s.to_str()).unwrap_or("");

    shell_dispatch.ShellExecute(
        &BSTR::from(exe.to_string()),
        &VARIANT::from(BSTR::from(args)),
        &VARIANT::from(BSTR::from(dir_str)),
        &VARIANT::from(BSTR::from("open")),
        &VARIANT::from(SW_SHOWNORMAL.0),
    )
}

pub fn launch_if_elevated() -> Result<()> {
    let keep_env = std::env::var(KEEP_ELEVATED_ENV).ok();
    let guard_env = std::env::var(DEELEVATED_GUARD_ENV).ok();
    let args: Vec<String> = std::env::args().collect();
    if should_skip_deelevation(keep_env.as_deref(), guard_env.as_deref(), &args) {
        return Ok(());
    }

    // SAFETY: each Win32 query uses dynamically sized buffers or matching
    // fixed-size structures, and every returned handle is wrapped in `Owned`.
    unsafe {
        let mut handle = HANDLE::default();
        OpenProcessToken(
            GetCurrentProcess(),
            TOKEN_QUERY | TOKEN_ADJUST_PRIVILEGES,
            &mut handle,
        )?;
        let current = Owned::new(handle);

        let elevation_full = token_elevation_is_full(*current)?;
        let current_rid = token_integrity_rid(*current)?;
        if !elevation_full || current_rid <= MEDIUM_INTEGRITY_RID {
            return Ok(());
        }

        let shell_hwnd = GetShellWindow();
        if shell_hwnd.is_invalid() {
            return Ok(());
        }
        let mut shell_pid = 0u32;
        GetWindowThreadProcessId(shell_hwnd, Some(&mut shell_pid));
        if shell_pid == 0 {
            return Ok(());
        }

        let shell_proc = Owned::new(OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION,
            false,
            shell_pid,
        )?);
        let mut shell_token_raw = HANDLE::default();
        OpenProcessToken(
            *shell_proc,
            TOKEN_QUERY | TOKEN_DUPLICATE,
            &mut shell_token_raw,
        )?;
        let shell_token = Owned::new(shell_token_raw);

        let shell_rid = token_integrity_rid(*shell_token)?;
        let (_cur_user_buf, cur_sid) = token_user_sid(*current)?;
        let (_shell_user_buf, shell_sid) = token_user_sid(*shell_token)?;
        let same_user = EqualSid(cur_sid, shell_sid).is_ok();

        if !should_deelevate(elevation_full, current_rid, shell_rid, same_user) {
            return Ok(());
        }

        let _ = enable_impersonate_privilege(*current);

        let exe_path = std::env::current_exe()?;
        let exe = HSTRING::from(exe_path.as_os_str());
        let cwd_path = std::env::current_dir().ok();
        let cwd_wide = cwd_path.as_ref().map(|p| to_wide_null(p.as_os_str()));

        match launch_with_shell_token(*shell_token, &exe, cwd_wide.as_deref()) {
            Ok(info) => {
                let child = Owned::new(info.hProcess);
                drop(Owned::new(info.hThread));
                // `tauri dev` shuts down Vite when the original process exits.
                let mut code = 0;
                if cfg!(debug_assertions) {
                    WaitForSingleObject(*child, INFINITE);
                    let _ = GetExitCodeProcess(*child, &mut code);
                }
                std::process::exit(code as i32);
            }
            Err(primary_err) => {
                // If Windows explicitly demands elevation for this executable
                // (e.g. the user set the `RUNASADMIN` compatibility flag), do
                // not ask Explorer to ShellExecute it again—stay elevated
                // cleanly instead of triggering another elevation or loop.
                if is_elevation_required_error(&primary_err) {
                    return Ok(());
                }
                // In release GUI mode, fall back to asking Explorer to launch
                // Studio directly (works even if the `seclogon` service is
                // disabled). Always passes `--deelevated` so at most one
                // relaunch can ever occur. Never fall back to SAFER tokens.
                if !cfg!(debug_assertions)
                    && launch_via_explorer_shell(&exe, cwd_path.as_ref().map(|p| p.as_os_str()))
                        .is_ok()
                {
                    std::process::exit(0);
                }
                Err(primary_err)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HIGH_INTEGRITY_RID: u32 = 0x3000;

    #[test]
    fn skips_deelevation_when_guard_or_opt_out_present() {
        assert!(!should_skip_deelevation(None, None, &["studio.exe".into()]));
        assert!(should_skip_deelevation(Some("1"), None, &[]));
        assert!(should_skip_deelevation(Some("true"), None, &[]));
        assert!(should_skip_deelevation(None, Some("1"), &[]));
        assert!(should_skip_deelevation(
            None,
            None,
            &["studio.exe".into(), "--keep-elevated".into()]
        ));
        assert!(should_skip_deelevation(
            None,
            None,
            &["studio.exe".into(), "--deelevated".into()]
        ));
    }

    #[test]
    fn appends_deelevated_guard_flag_to_cmdline_and_args() {
        assert_eq!(
            append_guard_to_cmdline(r#""C:\Studio\Endfield-Studio.exe""#),
            r#""C:\Studio\Endfield-Studio.exe" --deelevated"#
        );
        assert_eq!(
            append_guard_to_cmdline(r#""C:\Studio\Endfield-Studio.exe" --foo"#),
            r#""C:\Studio\Endfield-Studio.exe" --foo --deelevated"#
        );
        assert_eq!(append_guard_to_args(""), "--deelevated");
        assert_eq!(
            append_guard_to_args("--open path"),
            "--open path --deelevated"
        );
        assert!(is_elevation_required_error(&Error::from(
            ERROR_ELEVATION_REQUIRED
        )));
    }

    #[test]
    fn only_deelevates_on_uac_split_token_with_lower_same_user_shell() {
        // Normal UAC split token: High app + Medium Explorer + same user -> de-elevate
        assert!(should_deelevate(
            true,
            HIGH_INTEGRITY_RID,
            MEDIUM_INTEGRITY_RID,
            true
        ));
        // UAC disabled / built-in Administrator (unsplit token): do NOT de-elevate
        assert!(!should_deelevate(
            false,
            HIGH_INTEGRITY_RID,
            MEDIUM_INTEGRITY_RID,
            true
        ));
        // Explorer itself runs at High IL (e.g. UAC off): drag-drop already works
        assert!(!should_deelevate(
            true,
            HIGH_INTEGRITY_RID,
            HIGH_INTEGRITY_RID,
            true
        ));
        // RunAs a different admin user: do NOT switch user profile
        assert!(!should_deelevate(
            true,
            HIGH_INTEGRITY_RID,
            MEDIUM_INTEGRITY_RID,
            false
        ));
        // Already at Medium IL
        assert!(!should_deelevate(
            true,
            MEDIUM_INTEGRITY_RID,
            MEDIUM_INTEGRITY_RID,
            true
        ));
    }

    #[test]
    fn extracts_arguments_after_quoted_or_unquoted_program() {
        assert_eq!(
            extract_command_args(
                r#""C:\Program Files\Endfield Studio\Endfield-Studio.exe" --foo "bar baz""#
            ),
            r#"--foo "bar baz""#
        );
        assert_eq!(
            extract_command_args(r#"C:\Studio\Endfield-Studio.exe --open path"#),
            "--open path"
        );
        assert_eq!(
            extract_command_args(r#""C:\Program Files\Endfield-Studio.exe""#),
            ""
        );
    }
}
