IndexTTS Studio 0.1.4 — 便携版（Windows x64）
================================================

这是已经配置好的整套软件，不是安装器。解压后直接运行，无需安装。

使用方法：
  1. 把 ZIP 内的整个文件夹解压到有约 20GB 可用空间的磁盘，例如
     D:\IndexTTS-Studio-0.1.4-Portable。不要在压缩包预览窗口里直接运行。
  2. 首次启动请双击本目录的 start-portable.cmd。
     它会把 .venv 的 Python 路径改到当前解压目录，然后启动 IndexTTS Studio 窗口。
  3. 首次启动成功以后，也可以直接双击 IndexTTS 2.5.exe。
  4. 所有设置、音色档案和生成音频都在本目录 data\ 下；移动或删除整个目录即可。

要求：
  Windows 10/11 x64；NVIDIA 显卡（8GB 显存最低；已用 RTX 4060 Laptop 8GB 验证）。
  首次加载模型可能需要几十秒。

请保留：
  .venv\、runtime\、checkpoints\、IndexTTS 2.5.exe、studio\、webui.py 等，不能只拿 exe。
  如果解压到含中文的路径，启动器会自动处理 wetext 的 ASCII 工作目录。

注意：
  - 本便携包为 0.1.4：新增多版本对比试听、字幕 SRT、seed、后期处理、原生文件夹选择、内嵌 API 管理台和主题同步等；包含句尾 120ms 安全留白与固定质量评测资产。
  - IndexTTS 2.5.exe 的版本资源为 0.1.4，仍由圆环科技部自签名证书签名；
    自签名不等于公共 CA 信任，Windows 仍可能提示“未知发布者”。
  - ZIP 本身是普通归档，没有 Authenticode 签名。随包 SHA256SUMS.txt 列出解压后的静态文件哈希
    （不含会按解压目录重写的 .venv\pyvenv.cfg），可用于逐文件核对；
    ZIP 文件自身的 SHA-256 见发布目录 dist\SHA256SUMS.txt。
  - 仅克隆你有权使用的人声。
