// 小站速记 —— 极简启动器
// 通过项目目录里的 run.bat 启动 Python；批处理控制台窗口保持隐藏。
// 启动器可以放在项目目录内，也可以放在普通目录：
//   1. 同目录有 run.bat：直接使用当前目录；
//   2. 同目录有 project.txt：读取第一行作为项目目录；
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

internal static class Launcher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    private static string FindProjectDirectory(string exeDir)
    {
        // 1. 启动器和项目在同一个目录里。
        if (File.Exists(Path.Combine(exeDir, "run.bat")))
        {
            return exeDir;
        }

        // 2. 启动器在普通目录里，同目录的 project.txt 写明项目目录。
        string config = Path.Combine(exeDir, "project.txt");
        if (File.Exists(config))
        {
            try
            {
                foreach (string raw in File.ReadAllLines(config))
                {
                    string candidate = raw.Trim().Trim('"');
                    if (candidate.Length == 0)
                    {
                        continue;
                    }

                    string full = Path.IsPathRooted(candidate)
                        ? candidate
                        : Path.GetFullPath(Path.Combine(exeDir, candidate));

                    if (File.Exists(Path.Combine(full, "run.bat")))
                    {
                        return full;
                    }
                }
            }
            catch
            {
                // 配置读不了就继续尝试同级目录。
            }
        }

        return null;
    }

    [STAThread]
    private static void Main()
    {
        const string caption = "小站速记";
        string exeDir = AppDomain.CurrentDomain.BaseDirectory;
        string projectDir = FindProjectDirectory(exeDir);
        if (projectDir == null)
        {
            MessageBoxW(
                IntPtr.Zero,
                "找不到 run.bat。请检查工作目录，或在启动器旁的 project.txt 中指定项目目录。",
                caption,
                0x10);
            return;
        }

        string batch = Path.Combine(projectDir, "run.bat");

        try
        {
            ProcessStartInfo start = new ProcessStartInfo();
            start.FileName = Path.Combine(Environment.SystemDirectory, "cmd.exe");
            start.Arguments = "/c \"\"" + batch + "\"\"";
            start.WorkingDirectory = projectDir;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.EnvironmentVariables["SHOPNOTE_LAUNCH"] = "exe";
            Process.Start(start);
        }
        catch (Exception ex)
        {
            MessageBoxW(
                IntPtr.Zero,
                "启动失败：\r\n" + ex.Message + "\r\n\r\n请直接双击 run.bat 试试，或查看项目里的 README.md。",
                caption,
                0x10);
        }
    }
}
