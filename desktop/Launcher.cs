using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
class Launcher {
    [STAThread] static void Main(string[] args) {
        var exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"SCP-Web\desktop\SCP-Studio.exe");
        try {
            if (!File.Exists(exe)) throw new IOException("请先完整解压，启动器与 SCP-Web 文件夹应在同一目录。");
            var info = new ProcessStartInfo(exe) {UseShellExecute=false,WorkingDirectory=Path.GetDirectoryName(exe)};
            if (args.Length == 1 && File.Exists(args[0]))
                info.EnvironmentVariables["SCP_OPEN_FILE"]=Path.GetFullPath(args[0]);
            Process.Start(info);
        } catch(Exception e) { MessageBox.Show(e.Message,"SCP Studio"); }
    }
}
