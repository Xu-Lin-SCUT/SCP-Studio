# SCP Studio

用于数字病理研究的桌面阅片工具。可以打开本机或 SSH 服务器上的全切片图像（WSI），绘制标注、配准对照切片、叠加热图，并在本机或服务器运行模型。仅供科研试用。

## 下载免安装版 · 0.3.1 RC18

按电脑型号下载**一个**压缩包，完整解压到可写目录。无需另装 Python。随包附有《快速开始》、公开 SVS 示例和 StarDist HE 模型。

| 电脑 | 下载 | 解压后打开 |
| --- | --- | --- |
| Windows 64 位（Intel / AMD） | [Windows x64 · ZIP · 195 MB](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc18/SCP-Studio-Windows-x64-0.3.1-rc18.zip) | 双击 `SCP Studio.exe`，保留旁边的 `SCP-Web` 文件夹 |
| Mac（Apple M 系列） | [macOS arm64 · ZIP · 111 MB](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc18/SCP-Studio-macOS-arm64-0.3.1-rc18.zip) | 打开 `SCP Studio.app` |
| Mac（Intel） | [macOS x64 · ZIP · 128 MB](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc18/SCP-Studio-macOS-x64-0.3.1-rc18.zip) | 打开 `SCP Studio.app` |
| Linux 64 位（Intel / AMD） | [Linux x64 · TAR.GZ · 193 MB](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/download/v0.3.1-rc18/SCP-Studio-Linux-x64-0.3.1-rc18.tar.gz) | 进入 `SCP Studio` 文件夹，运行同名程序 |

[版本说明与 SHA-256 校验值](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases/tag/v0.3.1-rc18) · [所有版本](https://github.com/Xu-Lin-SCUT/SCP-Studio/releases) · [Mac 和 Linux 启动说明](https://github.com/Xu-Lin-SCUT/SCP-Studio/blob/v0.3.1-rc18/desktop/UNIX.md) · [服务器推理指南](https://github.com/Xu-Lin-SCUT/SCP-Studio/blob/v0.3.1-rc18/docs/服务器推理.md)

- **Mac** 可在苹果菜单 → 关于本机查看芯片。应用尚未经过 Apple Developer ID 签名和公证，系统可能拦截首次启动。
- **Mac 和 Linux** 启动后请保留启动窗口。阅片页面会在默认浏览器中打开，连接本机 `127.0.0.1`，无需域名。Linux 版在 Ubuntu 22.04 图形桌面环境下构建测试。
- **升级前**请先导出重要标注和分析结果。建议将新版本解压到独立目录，保留旧版和草稿备份。

## 第一次使用

1. **打开切片**。可先用随包示例 `CMU-1-Small-Region.svs` 练习，或点击顶部「打开切片」选择本机文件。滚轮缩放，使用移动工具拖动画面。「原图已加载 · 数字放大」表示已经到达原图分辨率，继续放大不会增加细节。
2. **画标注**。选择类别后拖出矩形，或用多边形工具逐点描边，按 Enter 完成、Esc 取消。切回移动工具，点击矩形或右侧标注列表查看原图宽高。缺少实际尺寸时，在「图像 → 像素校准」填入已知的 X、Y 像素尺寸（μm/px）。
3. **保存工作**。点击「导出标注」选择本机或 SSH 目录。继续编辑建议保存手工标注 JSON。自动草稿存于本机，换电脑前请单独导出。模型结果和细胞核改类记录也需单独导出。

## 连接 SSH 服务器

点击顶部「SSH 远程」，选择一种连接方式。

- **账号密码**　填写 IP 或域名、端口、账号和密码。首次连接请与管理员核对主机指纹。会话最长保留 24 小时，退出后需要重新登录，密码不写入磁盘。
- **OpenSSH 密钥**　填写本机已配置的主机别名。配置文件通常位于 Windows 的 `%USERPROFILE%\.ssh\config` 或 Mac / Linux 的 `~/.ssh/config`。每位使用者需有自己的访问权限。

点击「浏览目录」选择切片，或填写完整路径后点击「直接打开文件」。只需要阅片时可以勾选「仅使用 SFTP」，服务器无需安装 Python 或 OpenSlide。部分普通图片和厂商格式需要完整传输或临时缓存，应先确认数据授权与磁盘空间。

## RC18 常用功能

| 要做什么 | 操作 |
| --- | --- |
| 对照连续切片 | 打开「双窗对比」，手动选择至少四对对应点，或读取 NPY 配准矩阵。迁移标注后检查组织边缘和局部偏差。 |
| 查看染色成分 | 在「图像 → 染色方案」选择 HE、IHC（H-DAB）、H-PAS 等。支持固定、自适应和自定义矩阵及灰度浓度预览。图像推测和颜色分离不能确认实际染料。 |
| 编辑已有 PKL | 「导入标注」后，在「图层」把区域或细胞核轮廓复制到标注页。修改会作用于副本，需从标注页重新导出。仅有中心点时无法还原轮廓。 |
| 查看模型分数 | 先打开对应切片，再点「图层 → 数值热图」。支持调整色带、阈值、透明度、平滑与归一化，悬停查看原始分数。 |
| 制作训练数据 | 在「导出标注 → 数据集 ZIP / 其他标注格式」选择标注来源、格式和图块参数。 |

## 本机与服务器推理

统一入口为 **图层 → 模型推理**。

- **本机**　内置 StarDist HE 明场细胞核分割，默认使用 CPU。可选视野中心、当前视野或选中区域，每边 16–1024 原图像素。Windows 版附带 DirectML，可在兼容显卡上使用。三平台均可选择装有 NumPy 和 ONNX Runtime 的可信 Python 环境。
- **服务器 / Slurm**　通过 SSH 打开服务器上的切片，点击「选择服务器 · 部署与 Python 环境」，在个人可写目录部署组件，再进入「整片 / 区域推理与任务管理」。可使用普通 Linux 服务器、新建 Slurm 作业，或复用本人获准使用的空闲作业。仅 SFTP 连接不能提交推理。
- **更新旧部署**　要使用新版 KFB 等读取器，请在原工作目录重新执行「一键部署」。计算节点需能读取切片及配套文件。服务器使用 CUDA 运行 StarDist 还需兼容的 `onnxruntime-gpu`、CUDA 和 cuDNN。自定义 PyTorch 模型需按[插件接口](https://github.com/Xu-Lin-SCUT/SCP-Studio/blob/v0.3.1-rc18/docs/服务器推理.md)接入。

服务器内置 StarDist 热图显示每个图块的平均核中心响应。该分数不能直接解释为细胞核数量、核密度或肿瘤概率。

## 文件格式速查

| 用途 | 常用格式 |
| --- | --- |
| 全切片与厂商格式 | SVS、NDPI、TIF / TIFF、QPTIFF、MRXS、SCN、BIF、KFB、IBL、SDPC、ZYP、DICOM 等 |
| 普通图片 | JPG / JPEG、PNG、BMP、WebP、TIFF |
| 标注和结果 | SCP JSON、区域 / 细胞核 PKL、QuPath GeoJSON、COCO / HoVer-Net JSON、PanNuke NPY、CoNSeP MAT、MoNuSeg XML、NuCLS CSV / 实例 PNG |
| 数值热图 | NPY、NPZ、H5、HDF5、CSV、JSON、PKL、PICKLE、PT、PTH、单通道 PNG、TIF、TIFF |
| 配准 | NPY 变换矩阵，可从本机或 SSH 读取 |

格式支持取决于内部数据结构、编码、配套文件和解码环境。MRXS 请保留同名目录。整片热图优先使用分块 H5、金字塔 TIFF 或 C 顺序 NPY。PNG / TIFF 默认作为图片打开，作为分数图时请走「数值热图」入口。PT / PTH 需包含支持的数值张量或字典。仅打开可信来源的序列化文件和模型插件。

## 开发与反馈

本页介绍的是 [RC18 发布源码](https://github.com/Xu-Lin-SCUT/SCP-Studio/tree/v0.3.1-rc18)。开发时请检出对应标签，避免默认分支与下载包版本不同。在 Python 3.12 虚拟环境中运行下列命令。

```bash
git clone --branch v0.3.1-rc18 --depth 1 https://github.com/Xu-Lin-SCUT/SCP-Studio.git
cd SCP-Studio
python -m pip install -r requirements.txt
python server.py --browser
```

源码启动后可打开自己的切片。涉及示例的测试需单独准备 OpenSlide 公开样本 `CMU-1-Small-Region.svs`。可参考[构建流程](https://github.com/Xu-Lin-SCUT/SCP-Studio/blob/v0.3.1-rc18/.github/workflows/portable.yml)和[本次自动化测试记录](https://github.com/Xu-Lin-SCUT/SCP-Studio/actions/runs/51262931581)。

[提交问题](https://github.com/Xu-Lin-SCUT/SCP-Studio/issues)时请附软件版本、操作系统、文件格式和复现步骤。请勿上传患者信息、实验室数据、服务器地址、账号、密钥或未经脱敏的日志。
