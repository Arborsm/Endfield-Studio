//! Explorer cannot drop files into a higher-integrity WebView2 window.
//! Undo elevation inherited from e.g. an administrator terminal before
//! creating either the window or the Python sidecar.
use std::mem::size_of;
use windows::{
    core::{Owned, Result, HSTRING, PCWSTR, PWSTR},
    Win32::{
        Foundation::HANDLE,
        Security::{
            AppLocker::{
                SaferCloseLevel, SaferComputeTokenFromLevel, SaferCreateLevel,
                SAFER_LEVELID_NORMALUSER, SAFER_LEVEL_OPEN, SAFER_SCOPEID_USER,
            },
            GetSidSubAuthority, GetTokenInformation, SetTokenInformation, TokenIntegrityLevel,
            SAFER_LEVEL_HANDLE, SID, TOKEN_MANDATORY_LABEL, TOKEN_QUERY,
        },
        System::{
            Environment::GetCommandLineW,
            Threading::{
                CreateProcessAsUserW, GetCurrentProcess, GetExitCodeProcess, OpenProcessToken,
                WaitForSingleObject, CREATE_UNICODE_ENVIRONMENT, INFINITE, PROCESS_INFORMATION,
                STARTUPINFOW,
            },
        },
    },
};

// Mandatory integrity SIDs have exactly one RID (S-1-16-<level>).
const MEDIUM: u32 = 0x2000;
#[repr(C)]
#[derive(Default)]
struct Integrity {
    label: TOKEN_MANDATORY_LABEL,
    sid: SID,
}

pub fn launch_if_elevated() -> Result<()> {
    // SAFETY: each query uses its matching fixed-size output structure.
    // All returned handles are owned, and the command line is a writable
    // copy because CreateProcessAsUserW may modify it.
    unsafe {
        let mut handle = HANDLE::default();
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut handle)?;
        let current = Owned::new(handle);
        let mut integrity = Integrity::default();
        let mut len = 0;
        GetTokenInformation(
            *current,
            TokenIntegrityLevel,
            Some(std::ptr::addr_of_mut!(integrity).cast()),
            size_of::<Integrity>() as u32,
            &mut len,
        )?;
        let rid = GetSidSubAuthority(integrity.label.Label.Sid, 0);
        if *rid <= MEDIUM {
            return Ok(());
        }

        let mut level = SAFER_LEVEL_HANDLE::default();
        SaferCreateLevel(
            SAFER_SCOPEID_USER,
            SAFER_LEVELID_NORMALUSER,
            SAFER_LEVEL_OPEN,
            &mut level,
            None,
        )?;
        let result = SaferComputeTokenFromLevel(level, None, &mut handle, Default::default(), None);
        let _ = SaferCloseLevel(level);
        result?;
        let limited = Owned::new(handle);
        // SAFER removes administrator rights but can retain a high integrity label.
        *rid = MEDIUM;
        SetTokenInformation(
            *limited,
            TokenIntegrityLevel,
            std::ptr::addr_of!(integrity).cast(),
            len,
        )?;
        let exe = HSTRING::from(std::env::current_exe()?.as_os_str());
        let mut command = GetCommandLineW().as_wide().to_vec();
        command.push(0);
        let startup = STARTUPINFOW {
            cb: size_of::<STARTUPINFOW>() as u32,
            ..Default::default()
        };
        let mut info = PROCESS_INFORMATION::default();
        CreateProcessAsUserW(
            Some(*limited),
            &exe,
            Some(PWSTR(command.as_mut_ptr())),
            None,
            None,
            false,
            CREATE_UNICODE_ENVIRONMENT,
            None,
            PCWSTR::null(),
            &startup,
            &mut info,
        )?;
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
}
