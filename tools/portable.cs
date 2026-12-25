// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 LingWindT
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

internal static class Portable {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr hwnd, string message, string title, uint style);

    [STAThread]
    static int Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string app = Path.Combine(root, "app");
        string runtime = Path.Combine(root, "runtime");
        try {
            if (!File.Exists(Path.Combine(app, "app.py"))) throw new FileNotFoundException();
            var start = new ProcessStartInfo(Path.Combine(runtime, "pythonw.exe"), "-I -B app.py");
            start.WorkingDirectory = app;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, @"tcl\tcl8.6");
            start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, @"tcl\tk8.6");
            start.EnvironmentVariables["PATH"] = runtime + ";" + Environment.SystemDirectory;
            start.EnvironmentVariables["SHOPNOTE_LAUNCH"] = "portable";
            Process.Start(start);
            return 0;
        } catch (Exception) {
            MessageBoxW(IntPtr.Zero, "请先将整个压缩包解压到可写目录，再双击小站速记。请保留 app 和 runtime 文件夹。", "小站速记", 0x10);
            return 1;
        }
    }
}
