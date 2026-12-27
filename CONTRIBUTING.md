# 贡献指南

欢迎贡献歌词。最省事的方式：在 [TTML 修改](https://rock-ttml.github.io/ttml-editor/) 里补好注音和翻译，登录 GitHub 后点「一键贡献」，自动查重、自动生成发行版。

## 手动提 Pull Request

1. 只新增或覆盖 `.ttml` 歌词文件，文件名用「歌名 - 歌手.ttml」。
2. 注音逐段与正文 span 一一对齐（begin/end 一致），禁止跨段合并；歌名、艺人、创作者信息不注音。
3. 同名覆盖保留原歌名歌手与文件名；含非 `.ttml` 文件或删除文件的 PR 转人工审核。
4. README 由工作流自动生成，不要手改 README。

## 提 Issue

- 歌词错误：用 Bug 模板，写歌名歌手与哪一行错。
- 想要的歌：用功能模板。
- 版权/侵权：邮件 rockdev2003@gmail.com，核实后删除。

## 许可证

仓库脚本与整理内容以 [AGPL-3.0](LICENSE) 开源；歌词版权归原作者所有。参与前请读 [行为准则](CODE_OF_CONDUCT.md)。
