# Star Agent Marketplace

[选片助手 · Shot Picker](shot-picker/skills/shot-picker/SKILL.md) 把本地照片和视频整理成可搜索的选片库。可以按场景浏览、并排对比、按动作定位视频片段，再给想保留的镜头标星并导出清单。

[personal-rules](personal-rules/AGENTS.md) 收录了我与编程助手协作时使用的规则，涵盖问题排查、改动授权和文件校验。可以直接阅读原文，也可以安装插件，在需要时让助手使用它。

## 安装

### Codex

首次使用时添加市场。

```sh
codex plugin marketplace add https://github.com/stardegithub/star-agent-marketplace.git
```

### Claude Code 和 CodeBuddy Code

首次使用时在客户端会话中添加市场。

```text
/plugin marketplace add https://github.com/stardegithub/star-agent-marketplace.git
```

### 选择要安装的插件

| 插件 | Codex | Claude Code 和 CodeBuddy Code |
| --- | --- | --- |
| 选片助手 | `codex plugin add shot-picker@star-agent-marketplace` | `/plugin install shot-picker@star-agent-marketplace` |
| 个人协作规则 | `codex plugin add personal-rules@star-agent-marketplace` | `/plugin install personal-rules@star-agent-marketplace` |

## 使用选片助手

安装后新开会话，指定原片目录和选片库的保存位置。客户端需要能查看图片并运行本地脚本。

> 用 shot-picker 初筛我指定的照片和视频。把同一场景的照片放在一起，标出视频里的关键动作和时间点，在当前项目生成选片库。保留原片。

打开生成的 `选片库/index.html` 即可选片。追加素材时沿用原目录和库名，更新后可以筛选「只看新增」。

- 运行需要 Python 3.10+ 和 Pillow 10.1+。视频抽帧需要 FFmpeg 或 `imageio-ffmpeg`。可在所用 Python 环境中运行 `python -m pip install "Pillow>=10.1" imageio-ffmpeg`。
- 预览会进入模型会话。生成的选片库和清单可能包含画面、文件名和原片路径，请勿随插件公开。星标保存在浏览器中，换设备前先导出星标 JSON。

## 使用个人协作规则

安装后新开一个会话，例如输入以下请求。

> 请用 personal-rules 检查这次改动是否超出需求范围，列出依据，先不要修改文件。

插件按需读取 [AGENTS.md](personal-rules/AGENTS.md)，安装时不会覆盖已有的全局或项目规则。原文沿用了个人 Windows 临时目录和 `kriss-coding-style` 技能名。该技能需另行提供。如果要长期使用，请先按自己的环境调整这两项，再将所需条款合并到自己的规则文件中。
