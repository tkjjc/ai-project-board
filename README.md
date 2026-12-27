# AI 项目看板

让 AI Agent 把任务书、测试结果和审核记录整理成一份可离线查看的中文看板。数据保存在本地 JSON 中。生成和更新只用 Python 3.9+ 标准库，打开快照只需浏览器。

![示例项目“溪畔小展”的总览，展示阶段路线、自检、放行、验收和运行结果](docs/preview.png)

## 直接交给 Agent

在目标项目的工作区打开具备文件读写和命令执行权限的 Agent，发送下面这段话。当前目录应当是你要管理的项目。

> 请阅读 https://github.com/tkjjc/ai-project-board 的 AI配置提示词.txt 和使用说明.md，把母版放到当前项目之外，在当前项目配置看板。先检查是否已有看板，只录入有依据的进度，不代替人员审核或签收。完成后给我快照路径、校验结果和待确认事项。

若 Agent 无法访问 GitHub，可先[下载完整仓库](https://github.com/tkjjc/ai-project-board/archive/refs/heads/main.zip)并解压，再把 [AI配置提示词.txt](AI配置提示词.txt) 和两个目录的位置交给它。只想预览时，双击解压后的 **项目看板.html** 即可。示例和三份证据均为虚构。

## 自己运行

从目标项目的上级目录执行以下命令，假设目标目录名为 `我的项目`，且已经存在。

```sh
git clone https://github.com/tkjjc/ai-project-board.git
cd ai-project-board
python -B board.py init "../我的项目" --name "我的项目"
cd "../我的项目/项目看板"
python -B board.py check
python -B board.py serve --open
```

macOS 和 Linux 可用 `python3`，Windows 也可用 `py -3`。初始化只会新建空白看板，已有同名目录时会停止。实时页仅监听本机，按 Ctrl+C 停止。Windows 下也可以双击 **启动实时看板.cmd** 或 **更新快照.cmd**。

## 怎样更新进度

八个页面分别展示总览、规划、独立审核、验收矩阵、交付与证据、项目动态、风险与裁定、分工与运行。工序自检、审核放行、验收签收和运行结果分别统计。只有执行状态为“已通过”且末次独审为“通过”的阶段才计入放行。

在新建的看板目录中运行 `python -B board.py draft --json`，只编辑返回的 `file`。用 `check` 校验候选，再用 `apply --base` 提交，原版本取自 **draft**。遇到冲突时重新读取并合并。工具会保留上一版数据，生成新的 HTML 快照。

完整命令、字段表和恢复方法见 [使用说明](使用说明.md)。真实项目的快照包含当时的项目数据，分享前请核对内容与授权。

## Agent 入口与验证范围

建议从看板目录启动客户端。若从业务仓库根目录工作，请明确让 Agent 读取 `项目看板/AGENTS.md`。初始化不会改动业务仓库根目录的规则文件。

| 客户端 | 入口 | 发布前检查 |
| --- | --- | --- |
| Codex CLI | [AGENTS.md](AGENTS.md) | 本地诊断确认指引已加载 |
| Claude Code | [CLAUDE.md](CLAUDE.md) | 本地模拟接口确认共用指引已加载 |
| Gemini CLI | [GEMINI.md](GEMINI.md) | 本地模拟接口确认共用指引已加载 |
| GitHub Copilot CLI | [.github/copilot-instructions.md](.github/copilot-instructions.md) 和 AGENTS.md | 本地模拟接口确认两份指引已加载 |
| Cursor | [AGENTS.md](AGENTS.md) | 按[规则文档](https://cursor.com/docs/context/rules)配置，未实测客户端 |
| 其他可读写文件和运行命令的工具 | [AI配置提示词.txt](AI配置提示词.txt) | 可手动提供提示词和路径 |

以上加载检查覆盖母版和初始化后的看板。命令流程另用真实临时项目验证，没有逐款调用云端模型完成任务。客户端版本、工作目录和权限都会影响自动加载。

## 开发与测试

在母版根目录执行以下命令。测试使用临时目录，不需要额外安装 Python 包。

```sh
python -B -m unittest discover -s tests -v
```

修改界面请编辑 `board.template.html`，执行 `python -B board.py build` 重新生成示例快照。
