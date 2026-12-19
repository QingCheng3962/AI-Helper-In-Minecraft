using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Windows.Forms;

namespace AafmPortable
{
    /// <summary>
    /// 便携启动器：单个 exe 内含全部运行文件（payload zip 追加在 exe 末尾）。
    /// 双击后首次解压到 %LOCALAPPDATA%\AI-Helper-In-Minecraft（或 /D=目录），
    /// 之后直接启动 AIHelper.exe；不需要安装向导。
    /// </summary>
    static class Program
    {
        private const string MAGIC = "AAFMINS1";
        private const int FOOTER = 48;

        [STAThread]
        static int Main(string[] args)
        {
            bool selfTest = false;
            bool force = false;
            string targetArg = null;
            foreach (string raw in args)
            {
                string a = raw ?? "";
                if (a.Equals("/SELFTEST", StringComparison.OrdinalIgnoreCase)
                    || a.Equals("--selftest", StringComparison.OrdinalIgnoreCase))
                {
                    selfTest = true;
                }
                else if (a.Equals("/FORCE", StringComparison.OrdinalIgnoreCase))
                {
                    force = true;
                }
                else if (a.StartsWith("/D=", StringComparison.OrdinalIgnoreCase))
                {
                    targetArg = a.Substring(3).Trim('"');
                }
            }
            try
            {
                string self = Process.GetCurrentProcess().MainModule.FileName;
                string target = !string.IsNullOrEmpty(targetArg)
                    ? Path.GetFullPath(targetArg)
                    : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "AI-Helper-In-Minecraft");

                long appOff;
                long appLen;
                using (FileStream fs = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    if (fs.Length < FOOTER) throw new Exception("不是有效的 AI Helper 便携 exe");
                    fs.Seek(-FOOTER, SeekOrigin.End);
                    byte[] footer = new byte[FOOTER];
                    int got = 0;
                    while (got < FOOTER)
                    {
                        int n = fs.Read(footer, got, FOOTER - got);
                        if (n <= 0) throw new EndOfStreamException();
                        got += n;
                    }
                    string magic = Encoding.ASCII.GetString(footer, 0, 8);
                    if (magic != MAGIC) throw new Exception("不是有效的 AI Helper 便携 exe（缺少文件尾标记）");
                    appOff = BitConverter.ToInt64(footer, 8);
                    appLen = BitConverter.ToInt64(footer, 16);
                }
                if (appOff <= 0 || appLen <= 0) throw new Exception("便携 exe 内的数据区损坏");

                string marker = Path.Combine(target, "portable.marker");
                string stamp = appOff.ToString() + ":" + appLen.ToString() + ":"
                    + new FileInfo(self).Length.ToString();
                bool needExtract = force
                    || !Directory.Exists(target)
                    || !File.Exists(Path.Combine(target, "main.py"))
                    || !File.Exists(Path.Combine(target, "runtime", "python", "python.exe"))
                    || !File.Exists(Path.Combine(target, "SnowLuma", "index.mjs"));
                if (!needExtract && File.Exists(marker))
                {
                    try
                    {
                        needExtract = File.ReadAllText(marker, Encoding.UTF8).Trim() != stamp;
                    }
                    catch
                    {
                        needExtract = true;
                    }
                }

                if (needExtract)
                {
                    if (selfTest)
                    {
                        Extract(self, appOff, appLen, target, null);
                    }
                    else
                    {
                        using (ExtractForm form = new ExtractForm())
                        {
                            form.Show();
                            Application.DoEvents();
                            Extract(self, appOff, appLen, target, form);
                            form.Close();
                        }
                    }
                    try
                    {
                        Directory.CreateDirectory(target);
                        File.WriteAllText(marker, stamp, Encoding.UTF8);
                    }
                    catch
                    {
                        // 忽略标记写入失败
                    }
                }

                if (selfTest)
                {
                    return 0;
                }

                string launcher = Path.Combine(target, "AIHelper.exe");
                if (!File.Exists(launcher))
                {
                    MessageBox.Show("找不到启动文件：" + launcher + "\r\n请重新下载便携 exe。",
                        "AI Helper", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    return 1;
                }
                ProcessStartInfo info = new ProcessStartInfo(launcher);
                info.WorkingDirectory = target;
                info.UseShellExecute = false;
                StringBuilder sb = new StringBuilder();
                foreach (string raw in args)
                {
                    string a = raw ?? "";
                    if (a.Equals("/SELFTEST", StringComparison.OrdinalIgnoreCase)
                        || a.Equals("--selftest", StringComparison.OrdinalIgnoreCase)
                        || a.StartsWith("/D=", StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }
                    sb.Append(' ').Append('"').Append(a.Replace("\"", "\\\"")).Append('"');
                }
                if (sb.Length > 0) info.Arguments = sb.ToString().Trim();
                Process.Start(info);
                return 0;
            }
            catch (Exception ex)
            {
                // 记录错误详情（静默自检时也能排查）
                try
                {
                    File.AppendAllText(Path.Combine(Path.GetTempPath(), "ahim-portable-error.txt"),
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " [" + (selfTest ? "selftest" : "gui") + "] "
                        + ex.ToString() + "\r\n", Encoding.UTF8);
                }
                catch { }
                if (!selfTest)
                {
                    MessageBox.Show("启动失败：" + ex.Message, "AI Helper",
                        MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                return 1;
            }
        }

        private static void Extract(string self, long appOff, long appLen, string target, ExtractForm form)
        {
            Directory.CreateDirectory(target);
            string tempZip = Path.Combine(Path.GetTempPath(),
                "ahim-portable-" + Process.GetCurrentProcess().Id + ".zip");
            try
            {
                using (FileStream src = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                using (FileStream dst = new FileStream(tempZip, FileMode.Create, FileAccess.Write, FileShare.None))
                {
                    src.Seek(appOff, SeekOrigin.Begin);
                    byte[] buf = new byte[1 << 20];
                    long remain = appLen;
                    while (remain > 0)
                    {
                        int want = (int)Math.Min(buf.Length, remain);
                        int n = src.Read(buf, 0, want);
                        if (n <= 0) break;
                        dst.Write(buf, 0, n);
                        remain -= n;
                    }
                }
                string targetFull = Path.GetFullPath(target).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
                using (ZipArchive zip = ZipFile.OpenRead(tempZip))
                {
                    long total = 0;
                    foreach (ZipArchiveEntry e in zip.Entries) total += e.Length;
                    long done = 0;
                    int count = 0;
                    foreach (ZipArchiveEntry entry in zip.Entries)
                    {
                        string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                        if (rel.EndsWith(Path.DirectorySeparatorChar.ToString())) continue;
                        string dest = Path.GetFullPath(Path.Combine(target, rel));
                        if (!dest.StartsWith(targetFull, StringComparison.OrdinalIgnoreCase)) continue;
                        string dir = Path.GetDirectoryName(dest);
                        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
                        if (File.Exists(dest))
                        {
                            try { File.SetAttributes(dest, FileAttributes.Normal); } catch { }
                        }
                        using (Stream zin = entry.Open())
                        using (FileStream zout = new FileStream(dest, FileMode.Create, FileAccess.Write, FileShare.None))
                        {
                            byte[] buf = new byte[1 << 16];
                            int n;
                            while ((n = zin.Read(buf, 0, buf.Length)) > 0) zout.Write(buf, 0, n);
                        }
                        try { File.SetLastWriteTime(dest, entry.LastWriteTime.LocalDateTime); } catch { }
                        done += entry.Length;
                        count++;
                        if (form != null && (count % 20 == 0))
                        {
                            form.UpdateProgress(done, total, entry.FullName);
                            Application.DoEvents();
                        }
                    }
                    if (form != null) form.UpdateProgress(done, Math.Max(done, total), "完成");
                }
            }
            finally
            {
                try { File.Delete(tempZip); } catch { }
            }
        }
    }

    class ExtractForm : Form
    {
        private Label label;
        private ProgressBar bar;

        public ExtractForm()
        {
            Text = "AI Helper - 首次启动准备";
            Width = 500;
            Height = 160;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = false;
            MinimizeBox = false;
            label = new Label();
            label.Left = 16;
            label.Top = 16;
            label.Width = 460;
            label.Height = 44;
            label.Text = "正在解压运行文件（首次启动需要一点时间，之后秒开）…";
            bar = new ProgressBar();
            bar.Left = 16;
            bar.Top = 68;
            bar.Width = 460;
            bar.Height = 22;
            bar.Maximum = 1000;
            Controls.Add(label);
            Controls.Add(bar);
        }

        public void UpdateProgress(long done, long total, string name)
        {
            try
            {
                bar.Value = total > 0 ? (int)Math.Min(1000, done * 1000 / total) : 0;
                label.Text = "正在解压：" + name;
            }
            catch
            {
                // 忽略界面更新失败
            }
        }
    }
}
