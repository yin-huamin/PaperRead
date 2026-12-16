# PaperRead · 论文推文工作台

把一篇科研论文 PDF 变成一篇按你的写作规则、版式可直接粘贴到微信公众号的推文。

GitHub 仓库：<https://github.com/yin-huamin/PaperRead>

- 本地运行：一个 Python 进程 + 浏览器页面；Windows 下双击桌面 **PaperRead** 图标即可，无控制台窗口。
- 模型：DeepSeek `deepseek-flash`（当前 DeepSeek-V4.1-Flash，思考模式 high）。
- 输入：中英文文本型 PDF（正文主图按 `Fig. N | ...` / `Figure N.` 图注自动识别）。
- 输出：可编辑的 Markdown 全文 + 公众号样式预览 + 论文原图 + 2.35:1 封面 + 标题/摘要/原文链接。
- 发布：生成「一键复制到公众号」的富文本（内联样式 + 内嵌图片）。**不会自动调用微信接口或自动发布**，原因见下文。
- 这个仓库**不含任何人的 API Key、历史文章数据或本机路径**；每个使用者都需要填写自己的 DeepSeek API Key。

## 项目描述

PaperRead 是一个本地运行的「科研论文 → 微信公众号推文」工作台。你提供一篇 PDF 和一份写作 Prompt，它会：

1. 用 PyMuPDF 提取全文、图注和正文大图（矢量图按图注位置渲染裁剪）；
2. 把 PDF 以图文混排方式上传给 DeepSeek `deepseek-flash`（思考模式 high），让模型按你的 Prompt 和固定栏目要求生成文章；
3. 把模型输出渲染成参考公众号的版式（绿色栏目标题、红色重点、居中图片与图注、文末 AI 声明），并整理标题、作者、摘要、原文链接；
4. 在本地网页里编辑、实时预览，一键复制带内联样式和图片的富文本到公众号后台，或导出 HTML、图片包和 2.35:1 封面。

它适合需要定期解读论文的硕博研究生、课题组和科研公众号运营者。整个应用是单机的：数据在本地 `data/`，只调用 DeepSeek API，不会操作或发布到你的公众号。

## 界面预览

![工作台](docs/screenshots/workbench.png)

![生成的公众号推文](docs/screenshots/article.png)

更多截图见 `docs/screenshots/`（设置页、图片重新裁剪、封面裁剪）。

## 安装与启动（Windows）

获取代码（任选其一）：

```bash
git clone https://github.com/yin-huamin/PaperRead.git
cd PaperRead
```

或在 GitHub 仓库页面点击 **Code → Download ZIP** 并解压。

1. 安装 **Python 3.11**（建议 3.11），安装时勾选「Add python.exe to PATH」。首次使用需要联网下载三个依赖包：`requests`、`PyMuPDF`、`Pillow`。
2. 双击 **`setup.bat`**：
   - 已有 Python 环境时跳过安装，缺少依赖时才执行 `pip install -r requirements.txt`；
   - 如果还没有 `.env`，从 `.env.example` 复制一份；
   - 运行 `tools/install_shortcut.py`，在当前用户的桌面创建 **PaperRead** 图标。
3. 用记事本打开项目根目录的 `.env`，填入**你自己的** DeepSeek API Key 并保存：
   ```
   DEEPSEEK_API_KEY=sk-...
   ```
   Key 在 <https://platform.deepseek.com/api_keys> 创建，按量计费。仓库和发布包里都不包含 Key。
4. 双击桌面的 **PaperRead** 图标：后台启动并自动打开 `http://127.0.0.1:8765/`。再次双击只会重新打开页面，不会重复启动。
5. 要完全退出后台服务：页面 **设置 → 本地服务 → 退出 PaperRead 服务**（有任务正在生成时会拒绝退出，等它完成即可）。

不想用安装脚本或图标时：

```powershell
python -m pip install -r requirements.txt
copy .env.example .env        # 填好自己的 Key
python app.py                 # 或双击 start.bat（有控制台窗口，方便看日志）
```

Linux / macOS：安装 Python 3.11 和依赖后运行 `python3 app.py`（或 `./start.sh`）。桌面快捷方式安装脚本只支持 Windows。

> 桌面图标的生成脚本是 `tools/install_shortcut.py`，它使用当前 Python 解释器旁边的 `pythonw.exe` 作为启动目标，所以换电脑后重新运行一次 `setup.bat`（或该脚本）即可。
> 如果已经通过其他方式启动了服务，再双击图标只会打开已有页面。

## 使用流程

1. **上传**：`工作台 → 新文章` 或把 PDF 拖进页面（支持多选，逐篇排队）。
2. **等待**：页面显示阶段进度——本地解析图注图片 → 上传 DeepSeek（图文版式解析）→ 模型撰写 → 校验版式。一篇十几页论文通常 1–3 分钟。
3. **审阅编辑**：
   - 左侧是全文 Markdown，右侧是近似公众号的预览；修改会自动保存。
   - 格式：`## 栏目`、`**加粗**`、`==红色重点==`、`[[FIG:1|图注]]`（图片标记必须单独一行）。
   - `论文图片` 栏展示自动裁出的原图：可**替换**、**重新裁剪**（在整页上重新框选）、**插入正文**。
   - `公众号封面` 默认取图 1 顶部区域裁成 2.35:1；可换来源图、重新框选、下载。
   - 顶部 `需要留意` 会提示缺失栏目、缺失图片、缺少 DOI 等问题。
4. **复制到公众号**：
   - 点击 **复制到公众号**（剪贴板里是只含正文的富文本，带内联样式与内嵌图片）。
   - 打开公众号后台图文编辑器，直接粘贴正文。
   - 用右下角 `公众号字段` 的复制按钮分别填入：标题、作者、摘要、原文链接。
   - 用 `论文图片 → 下载封面` 上传封面（2.35:1 的 `cover.jpg`）。
   - 如果浏览器不允许写剪贴板，会弹出“全选后 Ctrl+C”的兜底窗口；如果粘贴到公众号后图片没有自动出现，请用 `下载图片包`，在后台正文里逐张上传原图，并用图片栏的 `插入正文` 生成对应图注。
5. **重新生成**：失败或想重试时，点右上角 `重新生成`（会新建一条记录，不覆盖当前编辑）。

## 版式（按参考文章复刻）

- 公众号标题 = 文章「题目」行（`期刊名 | 中文题目`）；正文从「导读」开始，没有“题目”栏目。
- 栏目顺序：题目 → 导读 → 文献信息 → 摘要概述 → 研究方法 → 主要研究结果 → 创新点 → 局限性 → 结语。
- 栏目小标题：17px、加粗、绿色 `rgb(64,118,0)`；正文 15px，普通段落首行缩进两格。
- 文献信息用无序列表 `- **字段**：内容`；创新点、局限性用有序列表；结果/方法用单独一行的加粗小标题。
- 图片居中；图注 14px、灰色 `rgb(136,136,136)`，格式 `图N | 中文短标题`。
- 红色重点：模型用 `==...==` 标记，渲染为 15px 红色（每节 1–3 处）。
- 文末：细分隔线 + `声明：` + AI 声明。
- 文章外字段：作者默认 `Ethan`，摘要默认等于标题，原文链接为 `https://doi.org/<DOI>`。

这些都可在设置页改作者/公众号名/模型/思考强度，或直接改 `prompt.txt`。

## 写作规则与文件

| 文件 | 作用 |
| --- | --- |
| `prompt.txt` | 写作规则（内容要求）。网页「设置」里可编辑，保存前自动备份到 `data/prompt_backups/`，也可恢复初始版本。 |
| `technical_contract.md` | 工具只读的技术格式约定：固定 9 个二级标题、`[[FIG:n|图注]]` 图片标记、`==红色重点==`、不加代码块等。每次生成时附在 `prompt.txt` 之后。 |
| `config.json` | 网页设置保存的非敏感配置（作者、公众号名、模型、思考强度等）；首次在设置页保存后生成。 |
| `.env` | 只放 `DEEPSEEK_API_KEY`（以及可选的接口地址/模型），不进版本库、不随发布包分发。 |

`prompt.txt` 里的作者、公众号名称等默认值可以被任意使用者按需修改；`Ethan` / `MetagenomeBioin` 只是发布时的默认署名。

## DIY 定制与二次开发

项目没有前端构建步骤（原生 HTML/CSS/JS），也没有框架限制，常见改造入口如下。

### 1. 改写作风格和文章结构（最常用）

- **文风、语气、内容规则**：改 `prompt.txt`，或在网页 `设置 → 写作 Prompt` 里改后保存。保存前会自动备份到 `data/prompt_backups/`，并可在设置页恢复初始版本。下一次生成生效。
- **输出格式**：改 `technical_contract.md`。它规定了 9 个二级标题、文献信息字段、结果小标题、`[[FIG:n|图注]]`、`==红色重点==` 等格式约定，每次生成时附在 `prompt.txt` 后面。工具靠这些标记完成解析、插图和渲染，改约定时请保持标记语法可解析。
- **增删栏目**：修改 `paperread/article.py` 的 `SECTION_ORDER`（`BODY_SECTIONS` 自动跟随），并同步修改 `technical_contract.md` 的栏目列表；如果新栏目要特殊排版，再改 `paperread/render.py` 里对应的渲染逻辑，并更新 `tests/test_article.py` 的示例。`题目` 要保留在第一位（用于公众号标题），正文从它后面的栏目开始渲染。
- **模型使用的格式提示**：`paperread/deepseek.py` 的 `compose_generation_text()` 决定 `prompt.txt` 和 `technical_contract.md` 如何拼接；system/安全策略等也可以在这里加。

### 2. 改公众号版式

输出的最终 HTML 在 `paperread/render.py`：

- `_h2()`：栏目标题样式（默认 17px、加粗、绿色 `rgb(64,118,0)`）；
- `_render_section_body()`：正文段落（15px、`&nbsp; &nbsp; ` 首行缩进）、列表、小标题与图片块；
- `_figure_html()`：图片与灰色图注（`图N | 中文短标题`）；
- `render_inline()`：`**加粗**` 与 `==红色重点==` 的行内渲染；
- `render_article()` 末尾：分隔线、`声明：` 和 AI 声明（文案来自 `config.py` 的 `disclaimer`）。

预览/下载 HTML 的基础 CSS 在 `render.py` 的 `STANDALONE_CSS` 和 `web/style.css`；复制到公众号的富文本只带内联样式，所以改 `render.py` 里的内联样式即可同步影响复制结果。想复刻另一套公众号模板（例如换主题色、字重、间距、图注字号）时，改这里并通过“复制到公众号”验证即可。

### 3. 改作者、公众号名、模型和 API 参数

- 非敏感设置：网页 `设置 → 模型与署名`，或直接改 `config.json`。可选项包括 `author`、`account_name`、`model`、`thinking`、`reasoning_effort`、`max_tokens`、`file_expires_seconds`、`figure_dpi`、`cover_ratio`、`clipboard_image_max_width`、`disclaimer`；默认值集中在 `paperread/config.py` 的 `DEFAULTS`。
- 密钥与接口地址：`.env` 里的 `DEEPSEEK_API_KEY`（必填），可选 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`。`.env` 被 `.gitignore` 忽略，也不应随发布包分发。
- 换模型：`deepseek-flash` / `deepseek-v4-pro` 等 DeepSeek 模型可在设置里直接换。换成其它厂商则不止改模型名：`paperread/deepseek.py` 依赖 DeepSeek Files API 的 `file_id` 图文解析；需要重写 `upload_pdf()`、`generate()` 及消息内容块，其他模块（解析、渲染、管线）可以复用。

### 4. 改图片抽取、图注和封面

图片逻辑在 `paperread/pdf_tools.py`：

- `CAPTION_RE` 识别 `Fig. N | ...` / `Figure N.` 图注，并排除 Extended Data / Supplementary；如果目标期刊用 `图 N`、`FIGURE N` 等格式，可扩展正则并用一篇样本 PDF 验证。
- `SEED_GAP`、`CHAIN_GAP`、`LABEL_MARGIN`、`TOP_BAND_RATIO/BOTTOM_BAND_RATIO` 控制“图注附近图形簇”的合并与扩边；矢量图整页渲染裁剪，所以不依赖 PDF 内嵌位图。先把样本 PDF 跑一遍看 `data/runs/<id>/figures/figN.png` 是否裁全。
- 模型通过正文里的 `[[FIG:n|图注]]` 引用图 N，本地图文件名也是 `figN.png`，因此编号必须和原文图号一致。图片栏的“替换/重新裁剪/插入正文”只是改本地文件或正文标记，不需要改代码。
- 封面：`make_cover()` 默认取图 1 顶部 2.35:1 区域；改 `config.py` 的 `cover_ratio` 可改比例，工作台里可换来源图或手动框选。想支持表格图或 Supplementary 图，可在 `extract_figures()` 中增加抽取规则，并复用同一个 `[[FIG:n|...]]` 标记。

### 5. 接入自动发布到公众号（未实现）

当前只交付到“复制富文本 / 导出”这一步。要自动写公众号草稿箱，可在 `paperread/web.py` 增加一个仅监听本机、带确认按钮的接口，处理流程大致是：

1. 用 `AppID/AppSecret` 获取 `access_token`（需 IP 白名单；官方规定发布/草稿箱接口要求认证账号，个人未认证订阅号通常不可用）；
2. 正文图片通过素材接口上传得到微信图片 URL 并替换 HTML 中的 `data:` 图片；封面通过永久素材接口得到 `thumb_media_id`；
3. 用 `render_article()` 生成的正文 HTML 调 `cgi-bin/draft/add`，标题、摘要、原文链接取返回的 `meta`；
4. 发布动作仍建议人工确认，不自动群发。

不要把 AppSecret 写进前端或提交到仓库；适配器应把密钥放 `.env` 或本地配置文件，并沿用“人工确认后执行”的原则。

### 6. 改界面、图标、端口与启动方式

- 界面：改 `web/index.html`、`web/app.js`、`web/style.css`，刷新页面即可（没有打包步骤）。
- 图标：`python tools/make_icon.py` 重新生成 `assets/paperread.ico`；`python tools/install_shortcut.py` 重建桌面图标。
- 端口/后台服务：`serve()` 和 `_find_port()` 在 `paperread/web.py`；入口参数在 `app.py`，例如 `python app.py serve --port 8765 --no-browser`。单实例信息保存在 `data/server.json`；退出接口是 `POST /api/shutdown`。
- 启动脚本：Windows 用 `setup.bat` / `start.bat`；Linux/macOS 用 `start.sh`；源文件都在根目录，可自行调整。

### 7. 测试与验收

```powershell
python -m unittest discover -s tests -v
node --check web/app.js
python app.py run "某篇论文.pdf"
```

改了解析或渲染规则后，至少保留 `tests/test_article.py` 的样例通过，并用一篇真实 PDF 检查图注、数字、`[[FIG:...]]` 与红字标记。共享前记得排除 `.env`、`data/`、`config.json` 和本地 `.lnk`（`.gitignore` 已覆盖）。

## DeepSeek 调用

- 模型：`deepseek-flash`（`config.json` / `.env` 可改），`thinking=enabled`，`reasoning_effort=high`。
- 上传：把 PDF 通过 Files API 以 `purpose=rich_layout_recognition` 上传，模型能看到文字和原位置的图。
- 本地：同一份 PDF 用 PyMuPDF 另抽全文与正文图，供预览、图片栏与下载，不依赖模型返回的图。
- 清理：每次生成结束（无论成败）都会删除 DeepSeek 上的上传文件；`file_expires_seconds` 作为额外保险。
- 成本：按 token 计费，一篇十几页论文大约几分钱到几毛钱人民币（以 DeepSeek 实时价格为准）；上传解析按 $0.225/1000 页计费。
- 上传的文件会发送到 DeepSeek；只建议处理已发表、可公开的论文，不要放未发表稿件或敏感材料。

## 为什么没有“自动上传到公众号”

微信公众号自 2025 年 7 月起回收了个人主体/未认证账号的发布能力接口；草稿箱接口也要求微信认证（以公众号后台「接口权限」为准）。因此当前版本：

- 不调用任何微信 API，不做浏览器模拟登录/自动点后台（有封号风险）。
- 交付到「可粘贴/可导出」的出稿页为止，最后一步由用户在公众号后台完成。
- 代码里没有不可用的上传按钮。以后如果有企业主体的认证订阅号/服务号（能拿到 AppID/AppSecret 并配置 IP 白名单），可在现有管线之上增加一个「写入草稿箱」适配器；发布仍建议保留人工确认。

## 数据、隐私与目录

```
PaperRead/
├─ app.py                 # 入口（serve / run）
├─ setup.bat              # Windows 首次安装：装依赖、建 .env、建桌面图标
├─ start.bat              # Windows 控制台启动（备用/排查问题）
├─ start.sh               # Linux / macOS 启动
├─ assets/paperread.ico   # 应用图标（桌面快捷方式）
├─ tools/install_shortcut.py  # 在当前桌面创建 PaperRead 图标
├─ tools/make_icon.py     # 重新生成图标
├─ prompt.txt             # 写作规则
├─ technical_contract.md  # 技术格式约定
├─ config.json            # 网页设置（运行后生成）
├─ .env.example           # API Key 模板（复制为 .env 填写）
├─ paperread/             # 后端：pdf_tools / deepseek / article / render / pipeline / web
├─ web/                   # 前端：index.html / app.js / style.css
├─ tests/                 # 解析与渲染单元测试
├─ docs/screenshots/      # 界面截图
└─ data/                  # 运行后生成：runs/<id>/、prompt_backups/、server.json、app.log
```

- 所有数据都在本机 `data/`；页面没有账号体系，不向任何第三方发送数据（除 DeepSeek API）。
- 生成的 PDF 会原样复制到 `data/runs/<id>/source.pdf`，方便重新裁剪图片；不想保留可删除对应目录。
- **分享给他人前不要打包自己的 `.env` 和 `data/`**：前者是 API Key，后者有论文和生成稿。项目提供 `.gitignore` 排除它们。
- 本发布包不包含测试 PDF 和版式参考文章；它们不属于运行时依赖。

## 已知限制

- **扫描版 PDF**（没有文本层）不在 v1 范围；需要 OCR 的版本后续再加。
- 图片按「图注紧邻页面图块」的规则裁切，适合 Nature 系等图注在下的双栏/通栏排版；图注在图上、图跨页、复杂拼版等情况可能裁不完整，可在图片栏重新裁剪或替换。
- 只提取正文主图（`Fig. N` / `Figure N.`），不包含 Extended Data / Supplementary 图和表格；不自动去出版社找补充材料。
- 红色重点、结果小标题、图注短标题由模型按格式约定生成，最终以编辑为准；AI 生成内容可能存在数字、组别顺序等细节偏差，发布前请核对。技术格式约定中已要求数字与组别顺序对应原文。
- 自动上传公众号未实现（见上）。

## 开发与测试

```powershell
python -m unittest discover -s tests -v
node --check web/app.js
python app.py run "某篇论文.pdf"     # 命令行生成
```

后端模块职责：

- `pdf_tools.py`：文本提取；按图注定位并渲染/裁出正文图；页图渲染；换图、重新裁剪、封面生成；图片压成 JPEG data URI。
- `deepseek.py`：Files API 上传/删除、Chat Completions 调用（thinking high）、错误中文化与重试。
- `article.py`：解析模型输出（9 个栏目、题目、文献信息字段、DOI、缺栏目警告）。
- `render.py`：Markdown → 内联样式公众号 HTML；红字、加粗、列表、图片/图注、声明；纯文本与独立 HTML。
- `pipeline.py`：任务队列/持久化、进度与错误、图片/封面编辑、重新生成。
- `web.py`：本地 HTTP API 与静态文件；仅监听 `127.0.0.1`；单实例与退出接口。
