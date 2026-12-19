using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Runtime.InteropServices;
using System.Threading.Tasks;

sealed class Studio : Form {
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    Func<Task<string>> checkDirty;
    bool external;
    readonly string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
    Process service;
    bool allowClose, checking;
    bool test;
    readonly bool ui=Array.IndexOf(Environment.GetCommandLineArgs(),"--ui-check")>=0;
    readonly bool real=Array.IndexOf(Environment.GetCommandLineArgs(),"--real")>=0;
    Studio(bool smoke) {
        test=smoke;
        Text="SCP Studio   ·   数字病理工作台";
        if (!Application.ExecutablePath.StartsWith(@"\\"))
            Icon=System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Width=1440; Height=930;
        if(!test) WindowState=FormWindowState.Maximized;
        else using(var g=CreateGraphics()) ClientSize=new System.Drawing.Size((int)(1440*g.DpiX/96),(int)(878*g.DpiY/96));
        Shown += Boot;
        FormClosing += ConfirmExit;
        FormClosed += (s,e) => { if (service!=null && !service.HasExited) service.Kill(); };
    }
    async void ConfirmExit(object sender, FormClosingEventArgs args) {
        if (test || allowClose || args.CloseReason!=CloseReason.UserClosing) return;
        if (external) {
            args.Cancel=MessageBox.Show(this,"关闭后浏览器将无法继续阅片。已保存修改并确定停止服务？",
                "SCP Studio",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)!=DialogResult.Yes;
            return;
        }
        if (checkDirty==null) return;
        args.Cancel=true;
        if(checking) return;
        checking=true;
        try {
            var dirty=await checkDirty();
            allowClose=dirty=="false" || MessageBox.Show(this,"仍有未保存的标注或未导出的细胞核修订。确定退出？",
                "SCP Studio",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
        } catch(Exception) {
            allowClose=MessageBox.Show(this,"无法核实保存状态。确定退出？","SCP Studio",MessageBoxButtons.YesNo)==DialogResult.Yes;
        } finally { checking=false; }
        if(allowClose) BeginInvoke((Action)Close);
    }
    async void Boot(object sender,EventArgs args) {
        try {
            var start=new ProcessStartInfo(Path.Combine(root,@"runtime\python.exe"), "-E -s -u server.py --port 0"+(ui?" --ui-check":test && real?" --real-test":"")) {
                WorkingDirectory=root, RedirectStandardOutput=true, UseShellExecute=false, CreateNoWindow=true
            };
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            service=Process.Start(start);
            string url=await service.StandardOutput.ReadLineAsync();
            if (url==null || !url.StartsWith("http://127.0.0.1:")) throw new Exception("本地阅片服务未能启动，请检查 Python 环境。");
            if (IsDisposed) return;
            try { await OpenEmbedded(url); }
            catch (Exception) {
                if (test) throw;
                if (!IsDisposed) OpenExternal(url);
            }
        } catch(Exception e) {
            if(IsDisposed) return;
            if(test) File.WriteAllText(Path.Combine(root,@"tests\desktop-error.txt"),e.ToString());
            else MessageBox.Show(e.Message,"SCP Studio");
            Close();
        }
    }
    // Keep WebView2 types out of the form and boot method so a missing DLL can fall back.
    async Task OpenEmbedded(string url) {
        var browser=new WebView2 { Dock=DockStyle.Fill };
        Controls.Add(browser);
        var folder=Directory.CreateDirectory(Path.Combine(root,".local","WebView2"));
        var env=await CoreWebView2Environment.CreateAsync(null, folder.FullName);
        await browser.EnsureCoreWebView2Async(env);
        var view=browser.CoreWebView2;
        checkDirty=()=>view.ExecuteScriptAsync("window.scpUnsaved?.() || false");
        view.Settings.IsZoomControlEnabled=false;
        view.Settings.AreDefaultContextMenusEnabled=false;
        view.NavigationStarting+=(s,e)=>{ if(!e.Uri.StartsWith(url)) e.Cancel=true; };
        view.NewWindowRequested+=(s,e)=>{e.Handled=true;};
        view.ContainsFullScreenElementChanged+=(s,e)=>{
            FormBorderStyle=view.ContainsFullScreenElement?FormBorderStyle.None:FormBorderStyle.Sizable;
            WindowState=FormWindowState.Maximized;
        };
        if(test) {
            view.WebMessageReceived+=async (s,e)=>{
                File.WriteAllText(Path.Combine(root,ui?@"tests\ui-desktop.json":real?@"tests\real-desktop.json":@"tests\desktop.json"),e.WebMessageAsJson);
                if(real) using(var f=File.Create(Path.Combine(root,@"tests\real-desktop.png")))
                    await view.CapturePreviewAsync(CoreWebView2CapturePreviewImageFormat.Png,f);
                Close();
            };
        }
        view.Navigate(url+"?desktop=1"+(test&&!ui?real?"&benchmark=real":"&benchmark=1":""));
    }
    void OpenExternal(string url) {
        checkDirty=null;
        while (Controls.Count>0) Controls[0].Dispose();
        external=true;
        WindowState=FormWindowState.Normal;
        ClientSize=new System.Drawing.Size(480,150);
        CenterToScreen();
        var label=new Label { Dock=DockStyle.Fill, TextAlign=System.Drawing.ContentAlignment.MiddleCenter,
            Text="WebView2 无法启动，已切换到浏览器模式。\n请保留此窗口。若浏览器未打开，请复制下方地址访问。" };
        Controls.Add(label);
        Controls.Add(new TextBox { Dock=DockStyle.Bottom, ReadOnly=true, Text=url });
        try { Process.Start(new ProcessStartInfo(url) { UseShellExecute=true }); }
        catch (System.ComponentModel.Win32Exception) { /* The address remains available for manual opening. */ }
    }
    [STAThread] static void Main(string[] args) {
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.Run(new Studio(Array.IndexOf(args,"--smoke")>=0 || Array.IndexOf(args,"--ui-check")>=0));
    }
}
