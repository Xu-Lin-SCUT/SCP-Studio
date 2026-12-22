# SCP Studio · macOS / Linux

完整解压。Mac 打开 SCP Studio.app，Linux 进入 SCP Studio 目录，打开同名可执行程序。选择可写位置，保留整个目录。Linux 使用图形桌面和默认浏览器。程序已包含 Python 与图像解码器。无需安装开发工具。macOS 版本没有 Apple Developer ID 公证，请按所在单位的安全政策使用。

启动后保留小窗口，浏览器仅访问本机 127.0.0.1。点击打开文件或浏览本机目录。可先用自带的 OpenSlide CMU 公开样本练习。退出前保存标注，修改过的细胞核需另行导出 PKL，然后关闭启动窗口。

SSH 可选 IP 或域名、端口、账号和密码，先核对服务器指纹，会话最长 24 小时，密码不落盘。密钥登录使用系统 /usr/bin/ssh 和个人 ~/.ssh/config。仅使用 SFTP 时无需在服务器执行 Python。仅在有权限且允许复制数据的位置使用。切片无需上传到本项目。

Mac 可用 ⌘S 保存、⌘Z 撤销、⇧⌘Z 重做。Linux 使用 Ctrl+S、Ctrl+Z 和 Ctrl+Y。本机导出会弹出系统保存对话框，取消不会标记为导出成功。草稿保存在 Mac 的 ~/Library/Application Support/SCP Studio 或 Linux 的 ~/.local/share/SCP Studio。概览缓存在 ~/Library/Caches/SCP Studio 或 ~/.cache/SCP Studio。

仅供科研试用。
