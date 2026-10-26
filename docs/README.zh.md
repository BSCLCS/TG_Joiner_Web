# TG Joiner Web

🌍 **语言：** [English](../README.md) | [Nederlands](README.nl.md) | [Español](README.es.md) | [Deutsch](README.de.md) | [Français](README.fr.md) | **中文** | [日本語](README.ja.md)

一个在**你自己的电脑**上运行的小型网页工具（Windows、macOS、Linux），用于研究公开的 Telegram 群组：获取群组信息和可见成员、搜索、阅读消息、查看用户资料、发现新群组。无需 Excel，无需宏，无需云端：所有数据都保存在你的电脑上。

---

## ⚠️ 请先阅读

**1. 仅限合法用途。** 请仅将本工具用于合法目的（例如研究、新闻报道、安全工作、管理你自己的社区）。请遵守 Telegram 的服务条款以及适用于你的隐私法律（欧盟的 GDPR 等）。你需要对自己的使用行为负责。请勿用于骚扰、跟踪、垃圾信息，或为滥用目的收集他人数据。

**2. 隐私。**
* 数据（群组、成员名称、消息、设置）**仅保存在你的电脑上**，位于 `data/` 文件夹中。敏感信息已加密。除 Telegram 本身外，不会向任何人发送数据。
* 成员列表、消息和 CSV 导出文件包含他人的**个人数据**。请妥善保管，不要分享，不再需要时请删除。
* **切勿分享**你的 `api_id`、`api_hash`、`data/` 文件夹或 `local.key`。不要把它们上传到 GitHub（`data/` 已在 `.gitignore` 中）。
* 使用完毕后，请通过**设置 → Factory Reset** 安全清除所有数据。

**3. Telegram 可能限制或封禁你的账号。** 在短时间内获取大量信息会触发 Telegram 的防洪保护（你会看到“FloodWait”提示），可能导致账号受限或被永久封禁，尤其是当行为看起来像爬取数据或发送垃圾信息时。
* **请使用一次性（burner）Telegram 账号**（使用独立的手机号/SIM 卡，不与你的真实身份或主账号关联）。**切勿使用你的主账号。**
* 分小批量操作，不要连续启动大量任务；看到防洪警告时请停止并等待。
* 无法保证账号一定安全。使用风险由你自行承担。

---

## 🚀 快速开始

### 🪟 Windows（请严格按此顺序操作）

1. 从 <https://www.python.org/downloads/> **安装 Python**（3.10 或更高版本）。安装时请勾选 **“Add python.exe to PATH”**。
2. **下载**本项目：绿色的 **Code** 按钮 → **Download ZIP**。
3. ⚠️ **先不要解压 ZIP，请先解除锁定：**
   * 右键点击下载的 `.zip` 文件 → **属性**。
   * 在*常规*选项卡底部，勾选**解除锁定**。
   * 点击**应用**，然后点击**确定**。
   * （如果没有看到这个复选框，说明文件没有被锁定，可以直接继续。）
4. **解压** ZIP（右键 → *全部解压缩…*）。
5. 打开解压后的文件夹，再打开 `tg_joiner_web` 文件夹，然后**双击 `start_windows.bat`**。
   * 第一次运行会安装所需的软件包（需要联网，大约一分钟）。
   * 如果出现蓝色的“Windows 已保护你的电脑”窗口：点击**更多信息 → 仍要运行**。
6. 浏览器会自动打开。如果没有，请把黑色窗口中的**启动链接**（`http://localhost:5000/go/...`）复制到浏览器。链接中的密钥每次启动都会变化。
7. 停止：在黑色窗口中按 `Ctrl+C`，或直接关闭该窗口。

### 🍎 macOS

1. 安装 Python 3（<https://www.python.org/downloads/>）。
2. 下载并解压项目。
3. 双击 `start_mac.command`（第一次：右键 → **打开**）。

### 🐧 Linux / 手动启动（任何系统）

```bash
cd tg_joiner_web
python -m pip install -r requirements.txt
python run.py
```

### 🐳 Docker（用于共享服务器）

```bash
cd tg_joiner_web
docker compose up -d --build
```
以 `accounts` 模式启动（使用用户名 + 密码登录）。使用 `python manage.py add-user <名称>` 创建用户。请在前面加上 HTTPS（`TGJ_HTTPS=1`、`TGJ_ALLOWED_HOSTS=...`）。

---

## 🔑 首次使用：连接你的（burner）Telegram 账号

1. 使用你的 **burner** 账号的手机号登录 <https://my.telegram.org>。
2. 打开 **API development tools** 并创建一个应用（名称随意）。
3. 复制你的 **API ID** 和 **API Hash**。
4. 在 TG Joiner 中进入 Telegram 部分，粘贴 API ID 和 API Hash，输入手机号（国际格式，例如 `+8613812345678`）和 Telegram 发给你的登录验证码（如果设置了两步验证密码，还需输入该密码）。
5. 添加群组链接（`https://t.me/...`），然后开始使用。

---

## ✨ 它能做什么？

| 功能 | 说明 |
|---|---|
| **群组** | 添加群组链接，获取标题、成员数量和可见成员。可按名称或链接的一部分搜索你的群组（也支持 `@名称` 和 `t.me/名称`）。 |
| **搜索** | 在所有群组或某个群组中按姓名或用户名查找成员。可导出为 CSV。 |
| **消息** | 获取某个群组的消息，查看谁发了多少条、发了什么。 |
| **用户** | 打开已保存群组中某个人的 Telegram 资料。 |
| **发现** | 在 Telegram（以及你自己的群组/额外目标）中搜索最早可见消息不超过 7 天的群组，从而发现新群组。 |
| **邮件** | 定时发送包含新发现群组的邮件，可通过本机的 Outlook（Windows，经典版 Outlook）或 SMTP 发送。 |
| **7 种语言** | 英语、荷兰语、西班牙语、德语、法语、中文和日语。可在页面顶部切换。 |
| **Factory Reset** | 结束 Telegram 会话，覆盖并删除所有数据，验证没有残留，并重启程序。 |

本工具只**读取**信息，不会发送消息，也不会加入群组。

---

## 🔒 两种模式

| | `local`（默认） | `accounts` |
|---|---|---|
| 适用于 | 一个人使用自己的电脑 | 多人共享的服务器 |
| 登录 | 无，仅需启动链接 | 用户名 + 密码（至少 12 个字符，失败 5 次后锁定） |
| 网络 | 仅 `127.0.0.1`（本机） | 前面需要 HTTPS |
| 启动 | `python run.py` | `TGJ_MODE=accounts python run.py` + `python manage.py add-user <名称>` |

---

## 🧹 Factory Reset 与清理

设置 → Factory Reset（输入 `RESET`）。应用内的所有数据都会被覆盖并删除，程序随后重启。一次清除整个安装：先停止服务器，再运行 `python manage.py reset-all --yes`。

应用**无法**替你完成的事项：

| 位置 | 需要做什么 |
|---|---|
| 下载文件夹中的 CSV 导出文件 | 自行删除 |
| 浏览器标签页 / 历史记录 | 关闭标签页，必要时清除历史记录 |
| 磁盘可用空间（Windows） | 运行 `wipe_free_space.bat`（速度很慢） |
| SSD、页面文件、休眠文件 | 启用 BitLocker（Windows）/ FileVault（Mac） |
| 备份 / Time Machine | 自行删除 |

---

## 🛠️ 故障排除

* **“python is not recognized”**：重新安装 Python 并勾选 *Add python.exe to PATH*，或使用 `py` 启动器。
* **`pip.exe` 被阻止 / “DLL load failed”**：使用 `python -m pip install -r requirements.txt`。本应用只使用纯 Python 软件包。
* **5000 端口已被占用**：TG Joiner 可能已在运行。请关闭另一个窗口，或使用 `TGJ_PORT=5001` 启动。
* **Windows 仍然阻止 `start_windows.bat`**：右键该文件 → **属性** → **解除锁定**，或选择**更多信息 → 仍要运行**。
* **FloodWait / 账号受限**：停止操作，等待一段时间，并使用更小的批量。请参阅上面的警告。

## 🧪 测试

```bash
cd tg_joiner_web
python -m pip install pytest
python -m pytest tests -q
```

## 📄 免责声明

本软件按“原样”提供，不提供任何担保。作者不对滥用、Telegram 账号被封禁或受限，或任何损失承担责任。请仅在合法范围内使用，并遵守 Telegram 服务条款和适用的隐私法律。
