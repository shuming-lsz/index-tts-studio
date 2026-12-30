IndexTTS Studio 0.1.5 — 便携版（Windows x64）
================================================

这是已经配置好的整套软件，不是安装器。解压后直接运行，无需安装。

使用方法：
  1. 把 ZIP 内的整个文件夹解压到有约 20GB 可用空间的磁盘，例如
     D:\IndexTTS-Studio-0.1.5-Portable。请从解压后的目录启动。
  2. 首次启动请双击本目录的 start-portable.cmd。
     它会把 .venv 的 Python 路径改到当前解压目录，然后启动 IndexTTS Studio 窗口。
  3. 首次启动成功以后，也可以直接双击 IndexTTS 2.5.exe。
  4. 设置和音色档案保存在本目录 data\ 下。生成音频默认按角色保存到 data\outputs\。

要求：
  Windows 10/11 x64；NVIDIA 显卡（8GB 显存最低；已用 RTX 4060 Laptop 8GB 验证）。
  首次加载模型可能需要几十秒。

请保留：
  .venv\、runtime\、checkpoints\、IndexTTS 2.5.exe、studio\、webui.py 等，不能只拿 exe。
  如果解压到含中文的路径，启动器会自动处理 wetext 的 ASCII 工作目录。

注意：
  - 包内含 IndexTTS 2.5 权重。其他模型可在「模型管理」按需下载。
  - 0.1.5 支持音色定制、双模型硬件评估、下载暂停和续传、按角色保存和成品迁移。
  - IndexTTS 2.5.exe 版本为 0.1.5，由圆环科技部本地自签名。Windows 可能提示“未知发布者”。
  - ZIP 本身是普通归档，没有 Authenticode 签名。随包 SHA256SUMS.txt 列出解压后的静态文件哈希
    （不含会按解压目录重写的 .venv\pyvenv.cfg），可用于逐文件核对；
    ZIP 文件自身的 SHA-256 见发布目录 dist\SHA256SUMS.txt。
  - 仅克隆你有权使用的人声。
