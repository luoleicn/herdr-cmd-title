# herdr-cmd-title

English | [简体中文](README.zh-CN.md)

A [herdr](https://herdr.dev) plugin that names each tab after the **program** running in its current pane.

```
claude   codex   train.py   ssh   zsh
```

It reads no agent topics and shows no directory, branch or arguments. It answers one question: what is running in this tab right now?

## Install

Requires herdr 0.9.0+, Linux or macOS, and the system `/usr/bin/python3` (standard library only, no dependencies).

```sh
herdr plugin install luoleicn/herdr-cmd-title
herdr plugin action invoke luoleicn.cmd-title.restart   # start now instead of at the next herdr restart
```

From then on it starts with every herdr server.

### No name prompt for new tabs

Install runs one build step, `cmd_title.py setup` (listed on the install confirmation screen), which adds this under `[ui]` in herdr's `config.toml`:

```toml
prompt_new_tab_name = false
```

Clicking `+` or pressing `prefix+c` then creates a tab without asking for a name, and the plugin names it after the running program. Otherwise a name typed into the prompt counts as a manual name, and the plugin leaves that tab alone.

- The setting is added only when `config.toml` does **not** set it. A value you chose yourself (`true` or `false`) is left alone, including on reinstall and update.
- The file is found the way herdr finds it: `$HERDR_CONFIG_PATH`, else `$XDG_CONFIG_HOME/herdr/config.toml`, else `~/.config/herdr/config.toml`.
- Afterwards it runs `herdr server reload-config`, so open windows pick it up at once.

**Remote attach** (`herdr --remote`): the name prompt is drawn by the herdr client on the computer you attach from, which reads **that computer's** `config.toml`. The plugin cannot reach it. Add the line above there by hand, or run this once on that computer:

```sh
curl -fsSL https://raw.githubusercontent.com/luoleicn/herdr-cmd-title/main/cmd_title.py | python3 - setup
```

### Link a local checkout

```sh
git clone https://github.com/luoleicn/herdr-cmd-title.git
herdr plugin link ./herdr-cmd-title
python3 herdr-cmd-title/cmd_title.py setup              # plugin link skips build steps; run it once yourself
herdr plugin action invoke luoleicn.cmd-title.restart
```

## Naming rules

A tab is named after the foreground process of its **focused pane**.

| Running in the pane | Tab name |
|---|---|
| `claude --resume 0a51…` | `claude` |
| `codex` | `codex` |
| `ssh huoshan-1` | `ssh` |
| an idle shell | `zsh` |
| `node /…/bin/some-cli run` (a CLI tool started through its interpreter) | `some-cli` |
| `python3 train.py --cfg a.yaml` | `train.py` |
| `python -u /path/to/eval_policy.py` | `eval_policy.py` |
| `python3 -m pytest -x` | `pytest` |
| `python3` (REPL), `python3 -c "…"` | `python3` |

Every program shows its name only, without arguments. Python is the single exception: it shows the script or `-m` module it runs. Names longer than 32 columns are cut.

## Manual names

A tab you rename yourself is never overwritten. To hand such tabs back to the plugin:

```sh
herdr plugin action invoke luoleicn.cmd-title.unlock
```

At startup the plugin takes over tabs whose name is a bare number (how herdr shows a tab nobody named) and treats every other named tab as named by hand. When you switch from [herdr-auto-title](https://github.com/kryptamine/herdr-auto-title), the first start reads its records and takes over the tabs it had named.

## How it works

One long-running loop. Every second it sends one `session.snapshot` to the herdr socket, then `pane.process_info` for each tab's focused pane, and calls `tab.rename` only when a name changed. Measured at about 0.4% CPU and 14 MB of memory.

- Only one copy runs at a time: `restart` replaces the running one.
- The loop exits by itself about 10 seconds after the plugin is disabled or uninstalled, and about 30 seconds after herdr goes away.
- State and log: `~/.local/state/herdr/plugins/luoleicn.cmd-title/` (`state.json`, `cmd-title.log`).

Optional environment variables (set them in the environment that starts the herdr server):

| Variable | Default | Effect |
|---|---|---|
| `CMD_TITLE_POLL_MS` | `1000` | Poll interval in milliseconds |
| `CMD_TITLE_MAX` | `32` | Longest tab name, in columns |

## Uninstall

```sh
herdr plugin uninstall luoleicn.cmd-title   # for a linked checkout: herdr plugin unlink luoleicn.cmd-title
```

The loop exits within about 10 seconds. Tabs keep their last names.

## License

[0BSD](LICENSE): anyone may use, copy, modify and distribute this for any purpose, without keeping a copyright notice.
