# SCP Studio

Windows 数字病理科研阅片工具。支持本机阅片、SSH 分段读取平铺彩色 SVS/TIFF、标注与双窗配准。仅供科研使用。

## Windows x64 免安装版

[下载 0.3.1 RC2 压缩包](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc2/SCP-Studio-Windows-x64-0.3.1-rc2.zip)

完整解压后双击 SCP Studio.exe，保留旁边的 SCP-Web 文件夹。随包提供快速开始指南和 OpenSlide 公开示例 CMU-1-Small-Region.svs。远程阅片需要个人 SSH 配置。候选版仅供科研试用，更新前请先导出标注。

## 开发启动

在项目根目录使用 Python 3.12，执行以下命令。

    python -m pip install -r requirements.txt
    python server.py --browser

客户端使用 WebView2。用独立虚拟环境执行 desktop/runtime.py，按 desktop/build.cmd 引用放置 WebView2 SDK 的 x64 加载器和 .NET Framework 程序集，再运行 desktop/build.cmd。预编译程序、示例玻片和测试输出不随源码分发。涉及样本的测试需自行准备 OpenSlide 的公开 CMU-1-Small-Region.svs。

不要提交切片、标注、连接配置、密钥或测试产物。仅在本机使用浏览服务。
