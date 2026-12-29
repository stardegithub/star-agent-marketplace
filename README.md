# Star Agent Marketplace

[personal-rules](personal-rules/AGENTS.md) 收录了我与编程助手协作时使用的规则，涵盖问题排查、改动授权和文件校验。可以直接阅读原文，也可以安装插件，在需要时让助手使用它。

## 安装

### Codex

```sh
codex plugin marketplace add https://github.com/stardegithub/star-agent-marketplace.git
codex plugin add personal-rules@star-agent-marketplace
```

### Claude Code 和 CodeBuddy Code

在客户端会话中依次执行以下命令。

```text
/plugin marketplace add https://github.com/stardegithub/star-agent-marketplace.git
/plugin install personal-rules@star-agent-marketplace
```

## 使用

安装后新开一个会话，例如输入以下请求。

> 请用 personal-rules 检查这次改动是否超出需求范围，列出依据，先不要修改文件。

插件按需读取 [AGENTS.md](personal-rules/AGENTS.md)，安装时不会覆盖已有的全局或项目规则。原文沿用了个人 Windows 临时目录和 `kriss-coding-style` 技能名。该技能需另行提供。如果要长期使用，请先按自己的环境调整这两项，再将所需条款合并到自己的规则文件中。
