# herdr-cmd-title

一个 [herdr](https://herdr.dev) 插件：把每个 tab 的名字设成它当前 pane 正在运行的**程序名**。

```
claude   codex   train.py   ssh   zsh
```

不读 agent 的话题、不显示目录和分支、不带参数，只回答一个问题：这个 tab 里现在跑的是什么。

## 安装

需要 herdr 0.9.0+，Linux 或 macOS，系统自带的 `/usr/bin/python3`（只用标准库，无依赖）。

```sh
herdr plugin install luoleicn/herdr-cmd-title
herdr plugin action invoke luoleicn.cmd-title.restart   # 立即启动，不用等 herdr 重启
```

或者 clone 下来本地链接：

```sh
git clone https://github.com/luoleicn/herdr-cmd-title.git
herdr plugin link ./herdr-cmd-title
herdr plugin action invoke luoleicn.cmd-title.restart
```

之后每次 herdr server 启动都会自动运行。

建议在 herdr 的 `config.toml` 里关掉新建 tab 时的命名提示，否则在提示里输入的名字会被当作手动命名：

```toml
[ui]
prompt_new_tab_name = false
```

## 显示规则

tab 名取自该 tab 中**获得焦点的 pane** 的前台进程。

| pane 里在跑 | tab 名 |
|---|---|
| `claude --resume 0a51…` | `claude` |
| `codex` | `codex` |
| `ssh huoshan-1` | `ssh` |
| 空闲的 shell | `zsh` |
| `node /…/bin/some-cli run`（经解释器启动的命令行工具） | `some-cli` |
| `python3 train.py --cfg a.yaml` | `train.py` |
| `python -u /path/to/eval_policy.py` | `eval_policy.py` |
| `python3 -m pytest -x` | `pytest` |
| `python3`（交互模式）、`python3 -c "…"` | `python3` |

除 python 外一律只显示程序名、不带参数；python 是唯一特例，显示它运行的脚本或 `-m` 模块。超过 32 列会截断。

## 手动改名

你手动改过名字的 tab，插件不会再覆盖。想把这些 tab 交还给插件：

```sh
herdr plugin action invoke luoleicn.cmd-title.unlock
```

插件启动时，名字是纯数字（herdr 未命名 tab 的默认样子）的 tab 会被接管，其他已有名字的 tab 视为手动命名。从 [herdr-auto-title](https://github.com/kryptamine/herdr-auto-title) 迁移时，第一次启动会读取它的记录，接管由它命名的 tab。

## 工作方式

一个常驻循环，每秒向 herdr socket 发一次 `session.snapshot`，再对每个 tab 的焦点 pane 发 `pane.process_info`，名字变了才 `tab.rename`。实测约 0.4% CPU、14 MB 内存。

- 同一时间只运行一份：`restart` 会替换正在运行的那份。
- 插件被禁用或卸载后，循环会在约 10 秒内自行退出；herdr 退出约 30 秒后也会退出。
- 状态和日志：`~/.local/state/herdr/plugins/luoleicn.cmd-title/`（`state.json`、`cmd-title.log`）。

可选环境变量（需要在启动 herdr server 的环境里设置）：

| 变量 | 默认 | 作用 |
|---|---|---|
| `CMD_TITLE_POLL_MS` | `1000` | 轮询间隔（毫秒） |
| `CMD_TITLE_MAX` | `32` | tab 名最长列数 |

## 卸载

```sh
herdr plugin uninstall luoleicn.cmd-title   # 本地链接的用 herdr plugin unlink luoleicn.cmd-title
```

循环会在约 10 秒内自行退出。tab 会保留最后的名字。

## 许可证

[0BSD](LICENSE)：任何人都可以以任何目的使用、复制、修改、分发，无需保留版权声明。
