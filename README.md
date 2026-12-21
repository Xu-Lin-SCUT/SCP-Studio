# SCP Studio

Windows、macOS 和 Linux 数字病理科研阅片工具。支持本机阅片、SSH 远程阅片、标注与双窗配准。仅供科研使用。

## macOS 与 Linux

[RC16 下载](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/tag/v0.3.1-rc16) · [启动说明](desktop/UNIX.md) · [服务器推理](docs/服务器推理.md)

## Windows x64 免安装版

[下载 0.3.1 RC11 压缩包](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc11/SCP-Studio-Windows-x64-0.3.1-rc11.zip)

完整解压后双击 SCP Studio.exe，保留旁边的 SCP-Web 文件夹。随包提供快速开始指南和 OpenSlide 公开示例 CMU-1-Small-Region.svs。远程阅片需要个人 SSH 配置。支持本机和 SSH 打开 JPG、PNG、BMP、WebP 和普通 TIFF。普通图片可能需要传输完整文件，解码受可用内存及解码器安全限制。候选版仅供科研试用，更新前请先导出标注。

## RC11 更新

- 底部显示当前倍率、原图倍率与 MPP。点击原图信息查看各层尺寸和倍率。估算倍率标有 ≈。
- 修复倍率滑条遮挡提示、SSH 切片匹配本地同名 PKL、仅含核中心的结果导出问题。
- 细胞核改类后，撤销和重做同步更新轮廓、分类计数与导出结果。请在「图层」中单独导出细胞核 PKL。

## 远程阅片

- 支持分段 NDPI、平铺 SVS/TIFF、荧光和普通图片。自动利用远端已有解码环境。远端没有 Python 或 OpenSlide 时，可用 SFTP 配合本机解码。勾选「仅使用 SFTP」可跳过命令探测。
- 浏览大目录时每页显示 100 项，搜索覆盖整个目录。远端需要授权读取权限和已验证主机指纹的免交互 SSH 连接。
- 每个视窗独立提示加载进度与失败重试。「原图已加载 · 数字放大」表示已达到原图分辨率。
- 单层分块 TIFF 可先看原图细节，按需生成全图概览。部分厂商格式需要确认后临时复制到本机，请留足空间并遵守数据访问规定。支持范围受具体编码、配套文件与解码器限制。

## 开发启动

在项目根目录使用 Python 3.12，执行以下命令。

    python -m pip install -r requirements.txt
    python server.py --browser

客户端使用 WebView2。用独立虚拟环境执行 desktop/runtime.py，按 desktop/build.cmd 引用放置 WebView2 SDK 的 x64 加载器和 .NET Framework 程序集，再运行 desktop/build.cmd。预编译程序、示例玻片和测试输出不随源码分发。涉及样本的测试需自行准备 OpenSlide 的公开 CMU-1-Small-Region.svs。

不要提交切片、标注、连接配置、密钥或测试产物。仅在本机使用浏览服务。
