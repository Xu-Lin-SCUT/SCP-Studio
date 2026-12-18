using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
class Launcher {
    [STAThread] static void Main() {
        var exe = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, @"SCP-Web\desktop\SCP-Studio.exe");
        if (!File.Exists(exe)) MessageBox.Show("请将启动器与 SCP-Web 文件夹放在同一目录。");
        else Process.Start(exe);
    }
}
