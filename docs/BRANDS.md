# Product icons · 产品图标

agentop 使用以下产品的官方图标帮助用户识别接入来源。三个 PNG 均直接来自下表所列的发布方，保留原始文件。网页和桌面浮窗从本地加载这些资源，无需访问图片托管网站。

The dashboard and floating panel use local, unmodified PNGs to identify supported products. Claude Code and Codex use their publishers’ official VS Code extension icons. Google Antigravity uses the full-color symbol from the Google press kit.

| Product | Publisher and original listing | Original PNG | Bundled file |
| --- | --- | --- | --- |
| Claude Code | [Anthropic · Claude Code for VS Code](https://marketplace.visualstudio.com/items?itemName=anthropic.claude-code) | [Extension 2.1.358 · 256 × 256](https://anthropic.gallerycdn.vsassets.io/extensions/anthropic/claude-code/2.1.358/1798084797136/Microsoft.VisualStudio.Services.Icons.Default) | [claude.png](../agentop/static/brands/claude.png) |
| Antigravity | [Google · Antigravity press assets](https://antigravity.google/press/) | [Icon, full color · 1024 × 1024](https://antigravity.google/assets/brand/press/antigravity-symbol-full-color.png) | [antigravity.png](../agentop/static/brands/antigravity.png) |
| Codex | [OpenAI · Codex for VS Code](https://marketplace.visualstudio.com/items?itemName=openai.chatgpt) | [Extension 26.51218.51550 · 385 × 385](https://openai.gallerycdn.vsassets.io/extensions/openai/chatgpt/26.51218.51550/1797992780646/Microsoft.VisualStudio.Services.Icons.Default) | [codex.png](../agentop/static/brands/codex.png) |

## Verification · 核验

The Marketplace listing identifier for Codex is `openai.chatgpt`. The listing’s `og:image` points to the publisher’s current extension icon. That address may change when the publisher releases a new version. The versioned URLs above identify the files used here.

在仓库根目录运行以下命令，核对本地文件与下列 SHA-256。也可下载表中的原始 PNG 并对照相同的校验值。

```sh
python -c "from hashlib import sha256; from pathlib import Path; [print(sha256(p.read_bytes()).hexdigest(), p.name) for p in sorted(Path('agentop/static/brands').glob('*.png'))]"
```

```text
cecb98e88d6e320db8fc12bcf59ee297ad18e64b28c483e4a66d4a069c2325ea antigravity.png
e8dba9ae740e482533638ba1f4a45f6dc79cf0695428977f085d210781ae094b claude.png
2ce1c57dd3b312417106a487815ab1235bddce17e1fa9b32a2f048bd71ee25d3 codex.png
```

## Attribution · 权属说明

The product names, icons and trademarks belong to their respective owners. agentop is an independent project. Use of these marks does not imply affiliation, sponsorship or endorsement. The project grants no rights to third-party marks. Check the publishers’ current brand guidelines before reusing them.

上述名称、图标和商标归各自权利人所有。agentop 为独立项目，与上述厂商无隶属、赞助或背书关系。项目代码的许可不授予第三方商标使用权。请在复用前核对厂商最新品牌规范。
