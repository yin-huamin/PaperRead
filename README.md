# PaperRead · 论文推文工作台

把科研论文 PDF 变成可直接粘贴到微信公众号的推文。

GitHub 仓库：<https://github.com/yin-huamin/PaperRead>

## 项目描述

PaperRead 是一个本地运行的论文推文工作台：上传 PDF 后，它会提取全文和正文图，调用 DeepSeek deepseek-flash 按你的 Prompt 成稿，再渲染成公众号版式，提供在线编辑、预览、图片/封面处理和复制到公众号的功能。所有生成记录只保存在本机。

- 输入：中英文文本型 PDF，自动识别正文主图（Fig. N）
- 输出：Markdown 全文、公众号预览、正文图、2.35:1 封面、标题/摘要/原文链接
- 版式：绿色栏目标题、红色重点、居中图片与灰色图注、AI 声明
- 启动：Windows 用桌面图标；Linux / macOS 用 start.sh
- 依赖：Python 3.11、requests、PyMuPDF、Pillow

## 项目结构

```text
PaperRead/
├── app.py                  # 程序入口
├── setup.bat / start.bat   # Windows 安装 / 启动
├── start.sh                # Linux / macOS 启动
├── prompt.txt              # 写作规则
├── technical_contract.md   # 输出格式约定
├── requirements.txt
├── .env.example
├── .gitignore / .gitattributes
├── LICENSE
├── assets/                 # 应用图标
├── paperread/
│   ├── config.py           # 配置
│   ├── deepseek.py         # DeepSeek 调用
│   ├── pdf_tools.py        # PDF 文本 / 图片 / 封面处理
│   ├── article.py          # 输出解析
│   ├── render.py           # 公众号版式渲染
│   ├── pipeline.py         # 任务管线
│   └── web.py              # 本地服务
├── web/                    # 前端页面
├── tools/                  # 图标与桌面快捷方式脚本
├── tests/                  # 单元测试
├── docs/screenshots/       # 界面截图
├── data/                   # 运行后生成：生成记录、图片、日志（不提交）
└── README.md
```

## 界面

![PaperRead 工作台](docs/screenshots/workbench.png)

## 快速开始

1. 安装 Python 3.11，安装时勾选 Add python.exe to PATH。
2. 获取代码：git clone https://github.com/yin-huamin/PaperRead.git，或下载 ZIP。
3. 双击 setup.bat：会按需安装依赖、创建 .env，并在桌面生成 PaperRead 图标。
4. 在 .env 中填写自己的 DeepSeek API Key（DEEPSEEK_API_KEY=...），模板见 .env.example。不要把自己的 .env 提交到仓库。
5. 双击桌面的 PaperRead 图标，浏览器会打开 http://127.0.0.1:8765/ 。

Linux / macOS：安装依赖后复制 .env.example 为 .env 并填好 Key，运行 ./start.sh（或 python3 app.py）。

要退出后台服务：页面「设置 → 本地服务 → 退出 PaperRead 服务」。

## 使用流程

1. 在「工作台」拖入 PDF（支持多选）。
2. 等待生成完成（通常 1–3 分钟），在左侧 Markdown 编辑、右侧预览。
3. 图片栏可替换图片、重新裁剪、插入正文；封面可更换来源图或重新裁剪。
4. 点「复制到公众号」，在公众号后台粘贴正文；再用右下角按钮复制标题、作者、摘要和原文链接，上传封面即可。

## DIY 定制

- 改文风/字数/栏目：编辑 prompt.txt（设置页也可编辑并自动备份）。
- 增删栏目或改输出格式：改 technical_contract.md，并同步修改 paperread/article.py 与 render.py。
- 改公众号版式：修改 paperread/render.py 中的标题、正文、图注和红色重点样式。
- 换模型或署名：在设置页修改，或改 config.json / paperread/config.py。
- 改图片抽取、封面和界面：分别看 paperread/pdf_tools.py、assets/ 与 web/；图标可用 tools/make_icon.py 重新生成。

## 已知限制

- 仅支持带文本层的 PDF，扫描版需自行 OCR。
- 图片自动裁切和模型生成内容可能需要人工调整与核对。
- 未实现自动发布，成稿需复制到公众号后台。

## 许可证

[MIT](LICENSE) © 2026 Yinhuamin
