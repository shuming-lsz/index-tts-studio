# -*- coding: utf-8 -*-
"""Native Windows folder picker for the WebUI output-path buttons.

A Gradio handler runs in a worker thread, so we spawn a short PowerShell/C#
helper that shows the Vista-style IFileOpenDialog with FOS_PICKFOLDERS instead
of calling Tk in that thread.  The chosen path is exchanged through a UTF-8
file because Windows console encodings are unreliable for non-ASCII paths.
The dialog title-bar icon is swapped to packaging/app.ico with WM_SETICON as
soon as the dialog window appears.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$folderPickerSource = @'
using System;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
/// <summary>
/// Present the Windows Vista-style open file dialog to select a folder. Fall back for older Windows Versions
/// </summary>
#pragma warning disable 0219, 0414, 0162
public class FolderSelectDialog {
    private string _initialDirectory;
    private string _title;
    private string _message;
    private string _fileName = "";
    
    public string InitialDirectory {
        get { return string.IsNullOrEmpty(_initialDirectory) ? Environment.CurrentDirectory : _initialDirectory; }
        set { _initialDirectory = value; }
    }
    public string Title {
        get { return _title ?? "Select a folder"; }
        set { _title = value; }
    }
    public string Message {
        get { return _message ?? _title ?? "Select a folder"; }
        set { _message = value; }
    }
    public string FileName { get { return _fileName; } }

    public FolderSelectDialog(string defaultPath="", string title="Select a folder", string message=""){
        if (string.IsNullOrEmpty(defaultPath)) defaultPath = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        InitialDirectory = defaultPath;
        Title = title;
        Message = message;
    }
    
    public bool Show() { return Show(IntPtr.Zero); }

    /// <param name="hWndOwner">Handle of the control or window to be the parent of the file dialog</param>
    /// <returns>true if the user clicks OK</returns>
    public bool Show(IntPtr? hWndOwnerNullable=null) {
        IntPtr hWndOwner = IntPtr.Zero;
        if(hWndOwnerNullable!=null)
            hWndOwner = (IntPtr)hWndOwnerNullable;
        if(Environment.OSVersion.Version.Major >= 6){
            try{
                var resulta = VistaDialog.Show(hWndOwner, InitialDirectory, Title, Message);
                _fileName = resulta.FileName;
                return resulta.Result;
            }
            catch(Exception){
                var resultb = ShowXpDialog(hWndOwner, InitialDirectory, Title, Message);
                _fileName = resultb.FileName;
                return resultb.Result;
            }
        }
        var result = ShowXpDialog(hWndOwner, InitialDirectory, Title, Message);
        _fileName = result.FileName;
        return result.Result;
    }

    private struct ShowDialogResult {
        public bool Result { get; set; }
        public string FileName { get; set; }
    }

    private static ShowDialogResult ShowXpDialog(IntPtr ownerHandle, string initialDirectory, string title, string message) {
        var folderBrowserDialog = new FolderBrowserDialog {
            Description = message,
            SelectedPath = initialDirectory,
            ShowNewFolderButton = true
        };
        var dialogResult = new ShowDialogResult();
        if (folderBrowserDialog.ShowDialog(new WindowWrapper(ownerHandle)) == DialogResult.OK) {
            dialogResult.Result = true;
            dialogResult.FileName = folderBrowserDialog.SelectedPath;
        }
        return dialogResult;
    }

    private static class VistaDialog {
        private const string c_foldersFilter = "Folders|\n";
        
        private const BindingFlags c_flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic;
        private readonly static Assembly s_windowsFormsAssembly = typeof(FileDialog).Assembly;
        private readonly static Type s_iFileDialogType = s_windowsFormsAssembly.GetType("System.Windows.Forms.FileDialogNative+IFileDialog");
        private readonly static MethodInfo s_createVistaDialogMethodInfo = typeof(OpenFileDialog).GetMethod("CreateVistaDialog", c_flags);
        private readonly static MethodInfo s_onBeforeVistaDialogMethodInfo = typeof(OpenFileDialog).GetMethod("OnBeforeVistaDialog", c_flags);
        private readonly static MethodInfo s_getOptionsMethodInfo = typeof(FileDialog).GetMethod("GetOptions", c_flags);
        private readonly static MethodInfo s_setOptionsMethodInfo = s_iFileDialogType.GetMethod("SetOptions", c_flags);
        private readonly static uint s_fosPickFoldersBitFlag = (uint) s_windowsFormsAssembly
            .GetType("System.Windows.Forms.FileDialogNative+FOS")
            .GetField("FOS_PICKFOLDERS")
            .GetValue(null);
        private readonly static ConstructorInfo s_vistaDialogEventsConstructorInfo = s_windowsFormsAssembly
            .GetType("System.Windows.Forms.FileDialog+VistaDialogEvents")
            .GetConstructor(c_flags, null, new[] { typeof(FileDialog) }, null);
        private readonly static MethodInfo s_adviseMethodInfo = s_iFileDialogType.GetMethod("Advise");
        private readonly static MethodInfo s_unAdviseMethodInfo = s_iFileDialogType.GetMethod("Unadvise");
        private readonly static MethodInfo s_showMethodInfo = s_iFileDialogType.GetMethod("Show");

        public static ShowDialogResult Show(IntPtr ownerHandle, string initialDirectory, string title, string description) {
            var openFileDialog = new OpenFileDialog {
                AddExtension = false,
                CheckFileExists = false,
                DereferenceLinks = true,
                Filter = c_foldersFilter,
                InitialDirectory = initialDirectory,
                Multiselect = false,
                Title = title
            };

            var iFileDialog = s_createVistaDialogMethodInfo.Invoke(openFileDialog, new object[] { });
            s_onBeforeVistaDialogMethodInfo.Invoke(openFileDialog, new[] { iFileDialog });
            s_setOptionsMethodInfo.Invoke(iFileDialog, new object[] { (uint) s_getOptionsMethodInfo.Invoke(openFileDialog, new object[] { }) | s_fosPickFoldersBitFlag });
            var adviseParametersWithOutputConnectionToken = new[] { s_vistaDialogEventsConstructorInfo.Invoke(new object[] { openFileDialog }), 0U };
            s_adviseMethodInfo.Invoke(iFileDialog, adviseParametersWithOutputConnectionToken);

            try {
                int retVal = (int) s_showMethodInfo.Invoke(iFileDialog, new object[] { ownerHandle });
                return new ShowDialogResult {
                    Result = retVal == 0,
                    FileName = openFileDialog.FileName
                };
            }
            finally {
                s_unAdviseMethodInfo.Invoke(iFileDialog, new[] { adviseParametersWithOutputConnectionToken[1] });
            }
        }

    }

    // Wrap an IWin32Window around an IntPtr
    private class WindowWrapper : IWin32Window {
        private readonly IntPtr _handle;
        public WindowWrapper(IntPtr handle) { _handle = handle; }
        public IntPtr Handle { get { return _handle; } }
    }
    
    public string getPath(){
        if (Show()){
            return FileName;
        }
        return "";
    }
}
'@
Add-Type -Language CSharp -TypeDefinition $folderPickerSource -ReferencedAssemblies ("System.Windows.Forms")

$owner = New-Object System.Windows.Forms.Form
$owner.TopMost = $true
$owner.StartPosition = 'CenterScreen'
$owner.ClientSize = New-Object System.Drawing.Size(1, 1)
$owner.ShowInTaskbar = $false
$owner.Opacity = 0

$initial = $env:INDEXTTS_FOLDER_PICKER_INITIAL
if (-not $initial) { $initial = [Environment]::GetFolderPath('UserProfile') }
$dlg = New-Object FolderSelectDialog($initial, '请选择输出文件夹', '')
$ok = $dlg.Show($owner.Handle)
$owner.Dispose()
if ($ok) {
    [System.IO.File]::WriteAllText($env:INDEXTTS_FOLDER_PICKER_RESULT, $dlg.FileName, (New-Object System.Text.UTF8Encoding($false)))
}
"""


def _powershell() -> str | None:
    for name in ("powershell.exe", "powershell", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    return None


def pick_folder(initial: str | None = None, timeout: float = 600.0) -> str | None:
    """Show the native folder chooser; return the absolute path or None on cancel."""
    if sys.platform != "win32":
        raise RuntimeError("文件夹选择对话框仅支持 Windows。")
    exe = _powershell()
    if not exe:
        raise RuntimeError("找不到 PowerShell，无法打开文件夹选择对话框。")
    encoded = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")
    with tempfile.TemporaryDirectory(prefix="indextts_pick_") as td:
        result_file = Path(td) / "picked.txt"
        env = os.environ.copy()
        env["INDEXTTS_FOLDER_PICKER_INITIAL"] = str(initial or "")
        env["INDEXTTS_FOLDER_PICKER_RESULT"] = str(result_file)
        cmd = [exe, "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-EncodedCommand", encoded]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                env=env, creationflags=_CREATE_NO_WINDOW)
        deadline = time.monotonic() + timeout
        icon = _app_icon_path()
        if icon is not None:
            icon_deadline = time.monotonic() + 20.0
            while proc.poll() is None and time.monotonic() < icon_deadline:
                hwnd = _find_dialog_window(proc.pid, _DIALOG_TITLE)
                if hwnd:
                    try:
                        _set_window_icon(hwnd, icon)
                    except Exception:
                        pass
                    break
                time.sleep(0.05)
        try:
            _out, err = proc.communicate(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise RuntimeError("文件夹选择窗口超时未响应。")
        if proc.returncode != 0:
            detail = (err or b"").decode("utf-8", "replace").strip()[-300:]
            raise RuntimeError("文件夹选择窗口打开失败：" + (detail or ("PowerShell 退出码 " + str(proc.returncode))))
        if not result_file.is_file():
            return None
        chosen = result_file.read_text(encoding="utf-8-sig").strip()
        return chosen or None


_DIALOG_TITLE = "请选择输出文件夹"
_ICON_HANDLES: list[int] = []


def _app_icon_path() -> Path | None:
    icon = Path(__file__).resolve().parent.parent / "packaging" / "app.ico"
    return icon if icon.is_file() else None


def _find_dialog_window(pid: int, title: str) -> int | None:
    """Return the top-level dialog window belonging to *pid* with *title*."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    found: list[int] = []

    def callback(hwnd, _lparam):
        wpid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(wpid))
        if wpid.value == pid and user32.IsWindowVisible(hwnd):
            n = user32.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value == title:
                    found.append(int(hwnd))
                    return False
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found[0] if found else None


def _set_window_icon(hwnd: int, icon_path: str | Path) -> bool:
    """Set the small and big title-bar icons of *hwnd* to *icon_path*."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    IMAGE_ICON = 1
    LR_LOADFROMFILE = 0x10
    WM_SETICON = 0x0080
    user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                  ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = wintypes.HANDLE
    cx = user32.GetSystemMetrics(49) or 16
    cy = user32.GetSystemMetrics(50) or 16
    hsmall = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
    hbig = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
    if not hsmall and not hbig:
        return False
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    if hsmall:
        user32.SendMessageW(hwnd, WM_SETICON, 0, hsmall)
        _ICON_HANDLES.append(hsmall)
    if hbig:
        user32.SendMessageW(hwnd, WM_SETICON, 1, hbig)
        _ICON_HANDLES.append(hbig)
    return True
