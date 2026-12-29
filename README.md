# 小站速记

《星布谷地》商店上架小助手。通过截图识别商品名，快速上架到星光小站。

## 快速开始

**[下载小站速记 · Windows 10 / 11 64 位](https://github.com/LingWindT/ShopNote/releases/latest/download/ShopNote.exe)**　[版本说明](https://github.com/LingWindT/ShopNote/releases/latest)

双击 **`ShopNote.exe`**。首次使用需要加载识别环境，进度条变回「框选商品」后即可识别。

1. **框选**　回到游戏，按 **Alt + 1** 拖框选中商品。
2. **核对**　按 **Alt + 3** 呼出窗口，如有「待检查」提示，点开核对。
3. **导出**　点「复制全部」，或点「去上架」填写星空码。核对清单后，点「上架至星光小站」才会发布。

| 速记 · 核对识别结果 | 上架 · 确认待发布清单 |
| :---: | :---: |
| ![速记页保留 10 行，第 10 行已售罄，标注将跳过](docs/images/capture.png) | ![上架页已跳过售罄项，填写星空码后可发布其余 9 件](docs/images/publish.png) |

## 怎么框选？

### 单件商品

只框商品名，避开购买按钮。走到下一件商品前，名字位置没变就按 **Alt + 2**，不用重新画框。

| 游戏画面 | 框选商品名 |
| --- | --- |
| ![茶几旁显示毛绒天空茶几和购买价格](docs/images/single.jpg) | ![只框住毛绒天空茶几六个字](docs/images/single-selection.jpg) |

### 整页商品

按 **Alt + 1** 重新拖框，选中整片商品卡。价格会自动过滤。

| 游戏画面 | 框选整页商品 |
| --- | --- |
| ![十张商品卡，末行第二张已售罄](docs/images/grid.jpg) | ![选区覆盖三行商品，避开上方分类](docs/images/grid-selection.jpg) |

这就是上方速记页的识别来源。10 张卡里有 1 张显示 ~~已售罄~~，复制或去上架时只带入 **9 件**。如果联机访客仍能购买，直接把灰色文字改成商品名，就能一起上架。

## 如何核对商品？

新收录的商品中有短名、词库外名称或售罄项时，提示音会响两声。点「待检查」集中核对。词库只提供建议，**点选推荐词后才会改名**。

「复制全部」或「去上架」前，如果有名称偏短、不在词库、置信度低于 95% 或疑似拆分的商品，会列出需要核对的名称和原因。选「否」可以先修改，选「是」继续当前操作。进入上架页不会自动发布。

![第一行把帽识别成冒，第二、三行把红色贝雷帽拆成了两行](docs/images/review.png)

- **错了一个字**　点第一行下方的「白色贝雷帽」，把「冒」改成「帽」。
- **一个名字被拆成两行**　点「合并下行」旁的「红色贝雷帽」，把第 2、3 行合成一件。
- **没有合适的推荐**　直接点商品名修改。漏了商品，点「＋ 添加商品」，输入名称后点 ✓。

框错了，点「撤回本次」。想恢复，再点「取消撤回」。

<details>
<summary>售卖架、下架与词库更新</summary>

在「售卖架」点「＋ 添加商品」，填写背包里的商品名和数量。价格可留空，像图中的「灰格地板」一样。

![售卖架的商品名、数量和选填价格，灰格地板只填写了数量 5](docs/images/shelf.png)

- **下架**　在「上架」或「售卖架」点「管理已上架」。这里只显示本机当天通过程序发布的记录，每天北京时间 06:00 刷新。售卖架下架会移除该条的全部数量。
- **词库**　在「设置 → 商品列表」更新词库，也可以手动加入新商品。

</details>

<details>
<summary>更新软件</summary>

- **从 v1.0.0 升级**　退出旧版，下载并运行[新版 EXE](https://github.com/LingWindT/ShopNote/releases/latest/download/ShopNote.exe) 一次。设置、账号预设和草稿会保留，无需手动下载 ZIP。
- **从 v1.0.1 起**　打开「设置 → 检查更新」。运行环境兼容时只下载程序小包，下次双击原 EXE 即可生效。平时不会自动检查。
- 如果小包更新后首次启动没能完成识别初始化，再次打开会恢复上个可用版本。

</details>

<details>
<summary>启动、输入法与快捷键问题</summary>

- **无法启动或输入法异常**　请检查文件完整性和可用磁盘空间，尝试从桌面等普通文件夹启动完整 EXE。
- **提示缺少 MSVCP140 或 VCRUNTIME140**　安装[微软 Visual C++ x64 运行库](https://aka.ms/vc14/vc_redist.x64.exe)后重新启动。
- **快捷键没反应**　退出旧版，再到右上角齿轮的「快捷键」里更换冲突的按键。

</details>

<details>
<summary>隐私与本机数据</summary>

截图仅在本机识别，不保存或上传。更新词库会读取星光小站公开数据。上架会发送账号表单、商品名和客户端标识，寄售还会发送数量和填写的价格。下架会发送商品编号和发布凭据。

单文件版的设置、草稿、账号预设和发布凭据位于 `%LOCALAPPDATA%\ShopNote\data`。请勿分享这个目录。运行环境和版本缓存保存在它旁边的 `bundles` 文件夹。手动检查软件更新会连接 GitHub，不上传个人设置、预设或截图。

</details>

<details>
<summary>从源码运行与构建</summary>

Windows x64 安装 Python 3.12 后，首次双击 `setup.bat` 安装依赖，之后双击 `run.bat` 启动。制作单文件 EXE 见[构建与发布](docs/构建与发布.md)。

</details>

<details>
<summary>商品词库免责声明</summary>

商品词库仅用于本机识别、名称核对和输入提示。商品名称及相关游戏内容的权利归各自权利人所有，不属于本项目的 AGPL 授权范围。词库可能有遗漏或滞后，请以游戏内显示为准。再分发前请自行核实授权。如有权利异议，请通过 [GitHub Issues](https://github.com/LingWindT/ShopNote/issues) 联系维护者，并注明相关条目，便于核查和处理。

</details>

<details>
<summary>许可、模型与截图来源</summary>

Copyright © 2026 LingWindT

小站速记自 v0.9.9 起，项目自有程序代码（包括 Python 代码、启动器源码和构建脚本）及原创图标按 **GNU Affero General Public License 第 3 版** 授权，仅适用第 3 版。SPDX-License-Identifier: AGPL-3.0-only

你可以依照[许可全文](LICENSE)运行、修改和再分发本程序，允许收费。在适用法律允许的范围内，本程序不提供担保。分发程序时请保留版权和许可声明，按许可提供对应源码。若修改后支持远程网络交互，应依第 13 条向所有通过网络与修改版交互的用户显著提供免费获取该版本对应源码的途径。

第三方库、模型和随附声明各自适用原许可。内置商品词库（assets/catalog.txt）、星光小站数据、游戏内容与第三方标识不在上述项目授权范围内。分发者须单独核实相关权利。保留词库不代表已取得公开再分发许可。

单文件版在 `%LOCALAPPDATA%\ShopNote\bundles\<环境编号>` 内附带运行库版本清单 `base/runtime/versions.txt`。Shapely 使用 GEOS 3.14.1（LGPL-2.1）。动态库在 `engine/shapely.libs`，对应源码在 `engine/sources`，许可见 `engine/shapely-2.2.0.dist-info/licenses/LICENSE_GEOS`。可以使用接口兼容的自编译动态库替换，也可以为调试这些修改进行逆向工程。

游戏截图由作者提供，仅用于操作演示，相关权利归原权利人所有。

源码包不含 OCR 权重。安装依赖时，RapidOCR 3.10.1 提供 PaddleOCR 的 PP-OCRv6 small 检测和识别模型，以及程序默认不启用的方向分类模型。三个 ONNX 文件均沿用上游版本，未修改。代码版权归 RapidOCR 作者，模型权重版权归百度及相关 PaddleOCR 权利人。

[Apache 2.0 许可全文](licenses/RapidOCR/LICENSE)和[模型来源与哈希](licenses/RapidOCR/MODEL_LICENSES.md)随包附送。离线重分发这些模型时保留适用的版权、署名和 NOTICE 声明，有修改须在修改文件中显著标明。此说明只涉及 RapidOCR 和上述模型，不为本项目、其他依赖、字体、词库或站点数据另行授权。

</details>

小站速记是 [LingWindT](https://github.com/LingWindT) 开发的非官方工具，与游戏官方及星光小站无隶属关系。项目代码采用 [AGPL-3.0-only](LICENSE)。
