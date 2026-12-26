// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 LingWindT
// Windows x64. The UI starts from a small independent layer. Python prepares OCR in the background.
using System;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Diagnostics;
using System.Text;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;

internal static class Single
{
    static readonly Assembly Self = Assembly.GetExecutingAssembly();
    static string Root, Build, RuntimeId;
    static string Text(string name) {
        using (var reader = new StreamReader(Self.GetManifestResourceStream(name)))
            return reader.ReadToEnd().Trim();
    }

    static int Verify(string message, string signature) {
        using (var rsa = new RSACryptoServiceProvider(new CspParameters(24) {
            Flags = CspProviderFlags.CreateEphemeralKey
        })) {
            rsa.FromXmlString(Text("public.xml"));
            return rsa.VerifyData(Encoding.ASCII.GetBytes(message), "SHA256",
                                  Convert.FromBase64String(signature)) ? 0 : 1;
        }
    }

    // Only compiled-in resources are extracted here. Never extract an online ZIP with this method.
    static void Install(string resource, string folder) {
        if (Directory.Exists(folder)) return;
        string temp = folder + ".part-" + Guid.NewGuid().ToString("N");
        Directory.CreateDirectory(temp);
        try {
            using (var zip = new ZipArchive(Self.GetManifestResourceStream(resource)))
                zip.ExtractToDirectory(temp);
            if (resource == "app.zip")
                File.WriteAllText(Path.Combine(temp, ".shopnote-app"), Build);
            Directory.Move(temp, folder);
        } finally {
            if (Directory.Exists(temp)) Directory.Delete(temp, true);
        }
    }

    static string App(string version) {
        return Path.Combine(Root, "apps", version);
    }

    static string Candidate(string file, string fallback) {
        string path = Path.Combine(Root, file);
        if (!File.Exists(path)) return fallback;
        string text = File.ReadAllText(path).Trim();
        Version version;
        if (Version.TryParse(text, out version) && version.Build >= 0 &&
            version.ToString(3) == text && version > new Version(fallback) &&
            File.Exists(Path.Combine(App(text), "app.py")) &&
            File.Exists(Path.Combine(App(text), ".shopnote-app"))) return text;
        return fallback;
    }

    static string Choose(bool running, out bool reverted) {
        string next = Path.Combine(Root, "pending.txt");
        string trial = Path.Combine(Root, "trial.txt");
        string current = Candidate("active.txt", Build);
        reverted = false;
        if (running) return current;
        if (File.Exists(trial)) {
            reverted = Candidate("trial.txt", current) != current;
            File.Delete(trial);
        }
        if (!File.Exists(next)) return current;
        string update = Candidate("pending.txt", current);
        if (current == update) File.Delete(next);
        else File.Move(next, trial);
        return update;
    }

    static void Prepare() {
        Directory.CreateDirectory(Root);
        Install("ui.zip", Path.Combine(Root, "base"));
        // An updated app may have retired the embedded version several releases ago.
        if (Candidate("active.txt", Build) == Build) Install("app.zip", App(Build));
        string engine = Path.Combine(Root, "engine.tar.xz");
        if (!File.Exists(Path.Combine(Root, "engine", "ready")) && !File.Exists(engine)) {
            string temp = engine + ".part";
            using (var input = Self.GetManifestResourceStream("engine.tar.xz"))
            using (var output = File.Create(temp)) input.CopyTo(output);
            File.Move(temp, engine);
        }
    }

    [STAThread]
    static int Main(string[] args) {
        bool verify = args.Length == 3 && args[0] == "--verify";
        bool check = args.Length == 1 && args[0] == "--check-unpack";
        try {
            if (verify) return Verify(args[1], args[2]);
            string local = check ? Environment.CurrentDirectory :
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (String.IsNullOrEmpty(local)) throw new DirectoryNotFoundException();
            string home = Path.Combine(local, "ShopNote");
            Build = Text("version");
            RuntimeId = Text("runtime-id");
            Root = Path.Combine(home, "bundles", RuntimeId);
            // Serialize extraction. A second invocation must not consume an update during this session.
            using (var gate = new Mutex(false, @"Local\ShopNoteSingleSetup")) {
                try { if (!gate.WaitOne(30000)) throw new TimeoutException(); }
                catch (AbandonedMutexException) { }
                try {
                    Prepare();
                    bool running = false;
                    Mutex instance;
                    if (Mutex.TryOpenExisting(@"Local\ShopNoteXingbuGudi.SingleInstance", out instance)) {
                        instance.Dispose();
                        running = true;
                    }
                    bool reverted;
                    string selected = Choose(!check && running, out reverted);
                    if (check) {
                        Console.WriteLine(selected);
                        return 0;
                    }
                    string runtime = Path.Combine(Root, "base", "runtime");
                    var info = new ProcessStartInfo(Path.Combine(runtime, "pythonw.exe"), "-I -B app.py") {
                        UseShellExecute = false, WorkingDirectory = App(selected), CreateNoWindow = true
                    };
                    var env = info.EnvironmentVariables;
                    env["SHOPNOTE_LAUNCH"] = "single";
                    env["SHOPNOTE_HOME"] = home;
                    env["SHOPNOTE_EXE"] = Self.Location;
                    env["SHOPNOTE_REVERTED"] = reverted ? "1" : "0";
                    env["SHOPNOTE_ENGINE_HASH"] = Text("engine-hash");
                    env["TCL_LIBRARY"] = Path.Combine(runtime, @"tcl\tcl8.6");
                    env["TK_LIBRARY"] = Path.Combine(runtime, @"tcl\tk8.6");
                    env["PATH"] = runtime + ";" + Environment.SystemDirectory;
                    using (var child = Process.Start(info)) {
                        // Keep the setup lock until the app has taken its single-instance mutex.
                        if (!running) {
                            for (int i = 0; i < 100 && !child.WaitForExit(30); i++) {
                                if (Mutex.TryOpenExisting(@"Local\ShopNoteXingbuGudi.SingleInstance", out instance)) {
                                    instance.Dispose();
                                    break;
                                }
                            }
                        }
                    }
                } finally { gate.ReleaseMutex(); }
            }
            return 0;
        } catch (Exception) {
            if (!check && !verify) MessageBox.Show("无法启动。请检查磁盘空间或重新下载完整 EXE。\n设置和账号预设保留在本机。",
                                                 "小站速记", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
