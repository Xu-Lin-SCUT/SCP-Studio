# SCP Studio

Windows 数字病理科研阅片工具。支持本机阅片、SSH 分段读取平铺彩色 SVS/TIFF、标注与双窗配准。仅供科研使用。

## 开发启动

在项目根目录使用 Python 3.12，执行以下命令。

    python -m pip install -r requirements.txt
    python server.py --browser

客户端使用 WebView2。用独立虚拟环境执行 desktop/runtime.py，按 desktop/build.cmd 引用放置 WebView2 SDK 的 x64 加载器和 .NET Framework 程序集，再运行 desktop/build.cmd。预编译程序、示例玻片和测试输出不随源码分发。涉及样本的测试需自行准备 OpenSlide 的公开 CMU-1-Small-Region.svs。

不要提交切片、标注、连接配置、密钥或测试产物。仅在本机使用浏览服务。
