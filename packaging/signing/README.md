# 圆环科技部 · 发布签名说明

IndexTTS Studio 0.1.1 开始使用本地自签名的代码签名证书，署名 **圆环科技部**。

## 当前证书

| 项 | 值 |
|---|---|
| Subject / Issuer | `CN=圆环科技部, O=圆环科技部, C=CN` |
| 类型 | Code Signing（EKU `1.3.6.1.5.5.7.3.3`），自签名 |
| 密钥 | RSA 3072，SHA-256 签名（signtool `/fd sha256`） |
| 有效期 | 2026-12-27 23:19 至 2029-12-27 23:29（本机时间） |
| 指纹（SHA-1） | `8FD87AF5FF0CDF35E1383A3FCBF457E307E45AEF` |
| 公钥证书 | `packaging/signing/yuanhuan-code-signing.cer` |
| 指纹锚点 | `packaging/signing/cert-thumbprint.txt` |

私钥只保存在当前用户的证书存储 `Cert:\CurrentUser\My\8FD87AF5FF0CDF35E1383A3FCBF457E307E45AEF`，不在 git 里。另有一份加密的 PFX 备份在 `dev-artifacts/signing-backup/`（被 gitignore；密码由当前用户的 DPAPI 保护）。

## 这能证明什么，不能证明什么

- 能证明：文件在签发后没有被改动，签名者证书是上面这张「圆环科技部」证书。启动器 exe 与安装程序的签名者都是这个 Subject。
- **不能消除其他 Windows 电脑上的“未知发布者”或 SmartScreen 提示**：它是自签名证书，不是受公共信任的 CA 证书。本次也没有自动把它塞进系统根证书库。
- 想在单台机器上让 Windows 完全信任：由用户本人决定是否把公钥证书安装到「受信任的根证书颁发机构」和「受信任的发布者」。这是一项信任决定，不应随安装包静默执行。
- 本次签名未加 RFC3161 时间戳。
- 要面向公众发布，应购买 OV/EV 代码签名证书，或使用有资格要求、需审核的 Microsoft Trusted Signing。

## 如何验证

```powershell
Get-AuthenticodeSignature -FilePath ".\dist\IndexTTS-Studio-Setup-0.1.1.exe" | Format-List Status, StatusMessage, @{n="Subject";e={$_.SignerCertificate.Subject}}, @{n="Thumbprint";e={$_.SignerCertificate.Thumbprint}}
```

在这次构建的本机上（未安装根信任）会看到 `Status=UnknownError`，消息为“证书链最终根证书不受信任”；`SignerCertificate.Subject` 必须是 `CN=圆环科技部, O=圆环科技部, C=CN`。如果在这台电脑手动信任了公钥证书，状态应为 `Valid`。`Status=NotSigned` 或 `HashMismatch` 才是失败。

`packaging\sign_release.ps1 -Path <文件> -VerifyOnly` 会核对签名者指纹并区分未签名/哈希不匹配。

## 重新构建与签名

安装包编译需要 Inno Setup 6.7+，本机在 `%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe`；签名工具使用 Windows SDK 的 x64 `signtool.exe`。

```powershell
# 重建启动器（PyInstaller）并调用 signtool 签名；证书不在时可加 -SkipSign 跳过
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build.ps1

# 重建离线安装包：脚本自动给 ISCC 传 SignTool，签名 Setup 与嵌入的 unins000.exe
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\build_installer.ps1

# 单独签/复核某个文件
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\sign_release.ps1 -Path ".\dist\IndexTTS-Studio-Setup-0.1.1.exe"
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\sign_release.ps1 -Path ".\dist\IndexTTS-Studio-Setup-0.1.1.exe" -VerifyOnly
```

## 文件位置

- 启动器：`IndexTTS 2.5.exe`（嵌入的 `CompanyName`/`LegalCopyright`/`Comments` 也改为圆环科技部，文件版本 0.1.1）。
- 安装程序：`dist/IndexTTS-Studio-Setup-0.1.1.exe`，以及 Inno 分卷 `-1.bin`（两个文件必须放一起）。
- 安装目录中的 `unins000.exe` 由 Inno 的 SignTool 机制生成并签名。

若需轮换证书：重新生成证书后，替换 `yuanhuan-code-signing.cer` 和 `cert-thumbprint.txt` 的指纹，并按上面的构建命令重新签名所有发布文件。
