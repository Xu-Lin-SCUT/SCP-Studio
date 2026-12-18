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
    readonly WebView2 browser = new WebView2 { Dock = DockStyle.Fill };
    readonly string root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
    Process service;
    bool allowClose, checking;
    bool test;
    readonly bool ui=Array.IndexOf(Environment.GetCommandLineArgs(),"--ui-check")>=0;
    readonly bool real=Array.IndexOf(Environment.GetCommandLineArgs(),"--real")>=0;
    Studio(bool smoke) {
        test=smoke;
        Text="SCP Studio   ·   数字病理工作台";
        Icon=System.Drawing.Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Width=1440; Height=930;
        if(!test) WindowState=FormWindowState.Maximized;
        else using(var g=CreateGraphics()) ClientSize=new System.Drawing.Size((int)(1440*g.DpiX/96),(int)(878*g.DpiY/96));
        Controls.Add(browser);
        Shown += Boot;
        FormClosing += ConfirmExit;
        FormClosed += (s,e) => { if (service!=null && !service.HasExited) service.Kill(); };
    }
    async void ConfirmExit(object sender, FormClosingEventArgs args) {
        if (test || allowClose || browser.CoreWebView2==null || args.CloseReason!=CloseReason.UserClosing) return;
        args.Cancel=true;
        if(checking) return;
        checking=true;
        try {
            var dirty=await browser.CoreWebView2.ExecuteScriptAsync("window.scpUnsaved?.() || false");
            allowClose=dirty=="false" || MessageBox.Show(this,"仍有未保存的标注或未导出的细胞核修订。确定退出？",
                "SCP Studio",MessageBoxButtons.YesNo,MessageBoxIcon.Warning,MessageBoxDefaultButton.Button2)==DialogResult.Yes;
        } catch(Exception) {
            allowClose=MessageBox.Show(this,"无法核实保存状态。确定退出？","SCP Studio",MessageBoxButtons.YesNo)==DialogResult.Yes;
        } finally { checking=false; }
        if(allowClose) BeginInvoke((Action)Close);
    }
    async void Boot(object sender,EventArgs args) {
        try {
            service=Process.Start(new ProcessStartInfo(Path.Combine(root,@"runtime\python.exe"), "-u server.py --port 0"+(ui?" --ui-check":test && real?" --real-test":"")) {
                WorkingDirectory=root, RedirectStandardOutput=true, UseShellExecute=false, CreateNoWindow=true
            });
            string url=await service.StandardOutput.ReadLineAsync();
            if (url==null || !url.StartsWith("http://127.0.0.1:")) throw new Exception("本地阅片服务未能启动，请检查 Python 环境。");
            var folder=Directory.CreateDirectory(Path.Combine(root,".local","WebView2"));
            var env=await CoreWebView2Environment.CreateAsync(null, folder.FullName);
            await browser.EnsureCoreWebView2Async(env);
            var view=browser.CoreWebView2;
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
        } catch(Exception e) {
            if(test) File.WriteAllText(Path.Combine(root,@"tests\desktop-error.txt"),e.ToString());
            else MessageBox.Show(e.Message,"SCP Studio");
            Close();
        }
    }
    [STAThread] static void Main(string[] args) {
        SetProcessDPIAware();
        Application.EnableVisualStyles();
        Application.Run(new Studio(Array.IndexOf(args,"--smoke")>=0 || Array.IndexOf(args,"--ui-check")>=0));
    }
}
