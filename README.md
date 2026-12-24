# NERV

> **AI-generated.** The code, tests and documentation in this repository were written by an AI (Claude, by Anthropic, using
> Claude Code), directed by a human. It has had automated tests and an AI security check, but **no professional security audit**.
> It can run commands on your Mac: read [Safety](#safety) first, and use it at your own risk.
>
> Unofficial fan theme: the look is inspired by *Neon Genesis Evangelion*. Not affiliated with or endorsed by its rights holders.
> The same app without the theme: [local-agent](https://github.com/Coderunner07/local-agent).

A coding agent and personal assistant that run on your own Mac (built and measured on an M5 MacBook Air, 16 GB). The model runs locally
on 127.0.0.1. Nothing is sent to a model provider.

## Run

```bash
./install.sh                      # once: llama.cpp, model (size + sha256 checked), reminder checker, `local-agent` command
```

| Command | What it does |
|---|---|
| `local-agent` | coding agent in the current folder, worked like Claude Code (below); `-c` resumes |
| `local-agent "fix the failing test"` | one task |
| `local-agent assistant` | secretary: reminders, notes, news, web search, this Mac, your server (`/me` `/reset`) |
| in the assistant: drag in a file, or the ＋ button in the web UI | analyse PDFs, documents, code, archives, binaries, images |
| `/magi <proposal>` or `magi: <proposal>` | the three MAGI vote on it (advice only) |
| "write me a report on ..." in the assistant, or **Docs** in the web UI | school documents in `documents/` (Markdown + Word copy; old versions in `documents/history/`), PDF via print |
| in the terminal assistant: "convert this video to mp3", "make yourself a skill that ..." | it installs a tool (`brew`, or `pip` into `toolbox/`) or writes a script in `skills/`, **after you type y** (or press **Allow** in the web UI) |
| **Skills** in the web UI | write, ask the model to write, edit, run and delete skills; not over `--lan`. A skill with the line `# internet: yes` gets the network but cannot read your files |
| "make an excel sheet for ..." | a real `.xlsx` with formulas, with a download button in the web UI |
| "every day at 8, check my server and tell me" | a scheduled task: the assistant does it itself, sends it to Discord and logs it in the "scheduled results" document (looks and writes files only) |
| "chart my expenses: ..." | a bar or line chart, shown in the chat |
| Docs styles: essay, report, notes | font, spacing, heading colour, page numbers |
| `local-agent ui` / `ui --phone` | web app on this Mac / also on your iPhone over Tailscale |
| `local-agent remind add "x" "tomorrow 9am"` | reminders without loading the model (`list`, `done N`, `delete N`) |
| `local-agent brief` | today's reminders and world and national headlines |
| `local-agent uncensored [assistant]` | same, with an abliterated model for pentests of your own machines and reverse engineering |
| `local-agent web URL` | read a page with the built-in browser (also `!local-agent web URL` inside the coding agent) |
| `local-agent stop` | unload the model, free the memory |

`./start.sh` / `./stop.sh` do the same for the model server alone.

## Coding agent in the terminal

| Type | What happens |
|---|---|
| `@src/app.py` | the file goes along with your message (Tab completes) |
| `!git status` | runs it yourself, as you, not sandboxed; the agent sees the output |
| `#use 4 spaces` | saved to `AGENTS.md` (or `CLAUDE.md`), read at every start |
| `/plan [task]` | it reads and proposes; nothing changes until you say yes |
| `/mode ask` | every file change is shown first and needs `y` (`a` = yes to all) |
| `/init` `/memory` | write or show the project notes |
| `/diff` `/undo` | what the last task changed, or put it back (needs git) |
| `/compact` `/context` `/clear` | manage the model's small memory |
| `/resume` `/status` `/help` | earlier conversations, current settings, the list |
| `.claude/commands/x.md` | becomes `/x`; `$ARGUMENTS` is what you type after it |

Ctrl-C stops the current task (twice at an empty prompt quits), `\` at the end of a line continues it.
From the shell: `--plan`, `--ask`, `-c`, and `cat log | local-agent -p "what failed?"`.
Not copied: subagents, MCP, hooks, web access from the agent, Shift-Tab and Esc keys.

## Tasks (a preview of how Claude Duet works)

Press **Tasks** in the web or native app, hand over a job (or tap a suggestion) and leave. It runs on the local model
in the background, shows a card when a step needs your Allow (you can keep chatting meanwhile), notifies you on the
Mac and keeps the result. "Every day at 8, ..." becomes a scheduled job. This Mac or Tailscale only.
Not copied from Duet: email and calendar, standing permissions, running while the Mac sleeps.

## Browser and Reddit

The assistant reads pages as plain text first; if a page is empty without scripts, it opens it in a windowless browser
(macOS WebKit, no cookies, nothing on this Mac or your network). A site that refuses stays refused.
Reddit forbids and blocks automated reading, so its pages are not opened. Ask "what does Reddit say about ..." and the
assistant gets titles and snippets from your search engine; for a whole thread, save it in your own browser and attach it.

## Choices

- **Runtime: llama.cpp `llama-server`.** One small process, Metal, OpenAI-compatible tool calls, exact control of
  context, slots and KV cache, bound to 127.0.0.1. Ollama (already installed) adds a manager layer and gives less
  control; its app is left alone. Loading uses `-lm none` (no memory mapping): with mapping, swap grew by 1 GB on
  load and the weights did not show up in the process's memory figure, so the watchdog could not see them.
- **Model: Qwen3.5-9B, Q4_K_S, Apache-2.0.** See the comparison below. Thinking is off, 16384 context, q8 KV cache.
- **Harness: own, about 750 lines (`agent.py`, `tools.py`).** The existing agents carry large prompts for an 8k
  window and lack the required guards. Ideas and adapted code: edit-match fallbacks from OpenCode (MIT) and Aider
  (Apache-2.0); read-before-edit, write guard and cap warning from little-coder (Apache-2.0); read caps and
  handoff-note compaction from PatchPal's write-up.

## Measured

Measured 2026-12-10 on the M5 Air 16 GB with Firefox open, Qwen3.5-9B Q4_K_S, 16384 context, `nice -n 19`.

| | |
|---|---|
| 31-minute bench: 2000-token generations | 13.7-14.5 tokens/s (mean 14.1), no downward trend |
| 31-minute bench: five-file edit task | 8 of 8 passed, 72-103 s each |
| Peak model memory | 5614 MB (budget 6144) |
| Memory pressure | never above warning (yellow); free memory low point 18% |
| Swap | 2361 -> 2835 MB (+474), of which 385 MB in one jump; no watchdog trip |
| Coding tasks | Qwen3.5-9B 9/9; Qwen2.5-Coder-7B 0/9 |
| Forced watchdog test (budget set to 1000 MB) | stopped agent and model; Firefox untouched |
| Coding tasks, rerun after adding the task-list tool | 9/9 |
| Vision model (4B + image encoder), one picture | answered correctly in 6 s, peak 4005 MB, pressure normal, swap +0 |
| Uncensored model, one 250-token answer | peak 5490 MB, pressure warning, swap +0 |

Not covered: Firefox had 8 content processes and no video was playing, so the "10+ tabs and a video" condition was
not verified. Unit tests and a browser check ran during the bench, which may have caused the swap jump.

Needs Python 3.12 or newer (Apple's built-in 3.9 cannot run it).

**Disk clean-up:** type `/clean` in the chat (web or terminal) for the 25 biggest things over 100 MB, each with a letter and a risk. `/clean B D` moves those to the Trash. HIGH ones are never moved. No model involved. It cannot see inside folders macOS blocks.

**Uninstall:** say "uninstall X" in the chat. Code (not the model) finds the app, its folders, settings and background service by exact name, shows them on one Allow card, and moves them to the Trash.

**Web chat:** New and Chats keep separate saved conversations, Stop cancels a reply, replies are formatted and copyable (Copy needs this Mac), Enter sends and Shift+Enter adds a line.

**Cowork:** press Cowork, name a folder in your home folder, give a task. The coding agent reads (also PDF, Word, pictures), moves, writes and shows its plan. It copies the folder to `data/cowork-backups` first (last 3 kept) and asks before deleting or leaving the folder. This Mac or Tailscale only.

**Extra tools:** exact arithmetic, file search (Spotlight), Mac status, open an app or file (after Allow).

**Office** (the Office button): Docs (Word, PDF), Sheets (a grid with live formulas, Excel, PDF) and Slides (themes, tables, charts, speaker notes, Present, PowerPoint, PDF). Each can open an existing file and has an Ask box where the model proposes changes you can undo. In chat: "make a spreadsheet with a bar chart" (styled header, money formats, filter, frozen header, a real Excel chart), "make a presentation about ...", "put 900 in B2 of my budget". Uses openpyxl and python-pptx in `vendor/`. Limits: sheets up to 500x30, first worksheet only; importing Word keeps text only; importing PowerPoint keeps text and tables.

## Safety

- Coding agent: file tools stay inside the project. Shell runs in a macOS sandbox: localhost network only, cannot
  signal other processes (so cannot touch Firefox), writes only in the project. Destructive commands, installs and
  outside paths ask first. Git projects get a checkpoint ref before every task.
- Assistant, in a terminal or the web chat on this Mac or Tailscale, not plain Wi-Fi ("auto mode"; the web asks with an Allow button): routine commands run at once in a sandbox that cannot change files, reach
  the network or read dotfiles, `~/Library` or its own data. It asks for destructive or blocked commands.
- Your server: only an allowlist of read-only checks runs without asking. If your account there may use `sudo` or
  `docker`, read every approval prompt with care.
- Web UI and phone: no shell on this Mac, no file access. Needs the key in the printed link (printed in a terminal only, never into a log; it is in `data/ui-key`). Never binds 0.0.0.0. Sandboxed commands cannot connect to the web UI or SearXNG, or read `data/` and `logs/`.
- The uncensored model gets no extra powers: the sandbox and approval prompts are code, not model behaviour. The
  coding agent's shell has no network, so test your server through `local-agent uncensored assistant` (commands run
  on the server over SSH, with approval). It refuses less, which also means it will suggest risky things without
  warning you. Only use it on machines you own or may test.
- Web text is untrusted: after reading it, the assistant cannot save memories or post to Discord in that turn, and
  after reading local files or server output it cannot go to the web in that turn.

Files and web pages are treated as untrusted. After reading one, the model cannot delete or complete reminders, save memories or post messages in that turn, and the chat says when something was blocked. After a private file was read, web searches and route lookups are blocked too. This lowers the risk of hidden instructions in a file; it does not remove it.

## What leaves this Mac

The model itself never leaves localhost. These features do use the network, and only the assistant uses them:

| Traffic | When | Turn off |
|---|---|---|
| Discord webhook | due reminders, daily briefing, messages you ask for | `local-agent remind discord off` |
| Google News, search engines | news, search, daily briefing | `BRIEF_TIME=` in `config.env` stops the daily one |
| Your server over SSH | server questions | `SERVER_HOST=` |
| Tailscale | only while `ui --phone` runs | don't run it |

The coding agent has none of this.

## Tune (`config.env`)

`CTX`, `MEM_BUDGET_MB`, `SWAP_GROWTH_MB`, `MIN_FREE_PCT_*`, `PRIORITY` (`background` = `taskpolicy -b`),
`NEWS_LANG`/`NEWS_COUNTRY` (guessed from your time zone), `BRIEF_TIME`, `IDLE_UNLOAD_MIN`.
Another model: set `MODEL_FILE`, `MODEL_URL`, `MODEL_SIZE`, `MODEL_SHA256`, then `./install.sh`.

## Reliability checks
The small model sometimes says it did something without doing it. In chat and in the coding agent a reply that
announces a step, or claims a file change, with no tool call is sent back once and then marked with ⚠. A saved
Python script is run for 5 seconds in an offline sandbox. `python3 tests/test_reliability.py` checks all of this.
`PROFILE=qwen38 ./install.sh`, then `PROFILE=qwen38 ./start.sh`, tries the abliterated Qwen3.8-9B distill.

## Check it

```bash
python3 tests/test_units.py       # safety rules, guards, reminders, UI access; no model
python3 tests/run.py              # the 9 coding tasks (--validate checks the tasks themselves)
./bench.sh 30                     # 30-minute speed and memory run
```

## Known limits

- Far weaker than Claude: small model, 8k context. Give it one clear task at a time. It can miss files in a
  refactor, invent facts, or report success too early, so read `/diff`.
- Memory is tight. With the model loaded, pressure is usually yellow. `local-agent stop` gives it back.
- Fanless: long runs may slow down.
- Reminders fire only while the Mac is awake (late ones fire on wake). The phone is a window to the Mac; the
  model does not run on the phone, and Discord is how reminders reach it.
- Discord is send-only.
- Personality is a notes file rewritten from chats, not training. It can drift; `/reset` clears it.
- A process that deliberately detaches itself could outlive the shell timeout.

## Native apps (Mac and iPhone)

One small app in `native/` that shows the web UI itself, so it looks and works the same. The app adds: finding or starting the server, the link kept in the Keychain, phone notifications for reminders, downloads, file picking and printing. The model and every safety rule stay on the Mac.

    native/build.sh mac              # builds and installs ~/Applications/NERV.app
    native/build.sh sim [DEVICE-ID]  # builds and starts it in the iOS Simulator
    native/check.sh                  # checks which links the app will send the key to

The Mac app finds the local server by itself and starts it if needed. On the iPhone, paste the link from `local-agent ui --phone` once (Tailscale on); it is kept in the Keychain. The app only accepts this Mac or Tailscale addresses.

A real iPhone: open `native/NERV.xcodeproj` in Xcode, pick your Apple ID under Signing & Capabilities, select the phone, press Run. With a free Apple ID the app expires after 7 days.

Limits: a phone notification covers only the next time of a repeating reminder until the app is opened again. The simulator and the 9B model together do not fit in 16 GB (the memory watchdog stops the model). Rebuild the Mac app if you move this folder.

## Self-improvement

NERV already writes itself skills and installs tools (you approve each). It now also keeps its own lessons: after a tool failed and it found what works, or after you correct it, it saves one line with `learn` to `data/lessons.md`. The newest 20 lines go into every prompt. It cannot save a lesson right after reading the web or a file. To undo a bad lesson, delete its line in that file. It never edits its own code.

**Unattended tools.** `draft_skill` lets NERV write itself a tool with no approval. A draft is tested at once and runs offline, blind to your files (it sees only `workspace/`), at most 10 drafts, and never right after reading the web or a file. A good one stays a draft until you promote it with `save_skill` (you read the code and approve). A task that hit an error and still got done also leaves one automatic lesson.

## Facts and pushback

After each answer NERV compares every price (€, $, £) with what its tools returned this turn and what you wrote. An unsupported price makes it rewrite once ("use only numbers the results show, or mark an estimate"); if it still can't source them, the answer ends with a warning listing them. The prompt also tells it to re-check or name its basis when you push back, to change an answer only for new evidence, and never to say listings "confirm" something unless a result this turn does. Quotations of 25 or more characters in quote marks are checked the same way. Search results now arrive as separate cut-off pieces (never one continuous text; forum pieces are marked as different comments by unknown authors, and page furniture such as dates is dropped). Only prices and quotes are checked (not specs, dates, names or paraphrases), and a price it worked out itself (a sum, a conversion) is flagged too.

If the user says "no, it's 54" and the model gives in without looking anything up, the code sends the answer back once to be checked. Sums, clock times ("8:15 - 47 min - 10 min") and date questions ("in 3 weeks", "days until 1 January") are worked out by code, not by the model; a clock time it worked out in its head is sent back once.

## Web search reads the pages

After each search NERV opens the top 3 results itself (`READ_TOP` in `config.env`, 0 turns it off), in parallel, 30 seconds at most, and adds the parts of each page that mention your question (up to 2,500 characters per page). Reddit is never opened (it blocks readers), pages with almost no text (built by scripts) are skipped, and a slow or failing site is dropped. The model gets this as 'PAGES OPENED AND READ' under the excerpts and may quote it. It costs a few seconds and about 2,000 tokens of context per search; the conversation may now use 1.6 times the context size in characters (was a fixed 12,000).

## Co-writer (Docs)

**Ask** and **Continue** no longer overwrite your text. The model's answer shows as a word-by-word diff (red = removed, green = added); click any change to leave it out, then **Apply n of m** or **Discard**. **Undo** still brings back the text from before. Works on the selection, or the whole document when nothing is selected; Continue writes the next paragraph at the cursor or end. It reads at most 3,500 characters at a time.

## Office features added

- **Sheets:** worksheet tabs (+ Sheet), bold and number formats (1,234.50, %, plain) per cell, kept in the .xlsx.
- **Slides and Docs:** a Picture button; uploads are re-encoded to PNG in `documents/media/` (the only place pictures may come from). In Slides a line `![](media/...)` puts the picture on the slide.
- **Docs:** comments on selected text, kept beside the document in `<name>.comments.json`; Done, Reopen and Delete on each.
- Not done: headers and footers, tracked changes, slide layouts and animations, charts of other kinds, cell colours and merged cells, sharing.

## LibreOffice (on demand)

LibreOffice 26.8 (`brew install --cask libreoffice`, 0.8 GB on disk) is started only for a conversion, with the lowest priority, one at a time, stopped after 2 minutes, and refused when less than 15% of memory is free. Nothing stays loaded. It makes the PDF buttons real PDFs (Docs, Sheets, Slides; the browser's print is the fallback) and opens old `.doc .xls .ppt .rtf .odt .ods .odp` files by converting them first.

## Open-source parts

- **CodeMirror 6** (MIT, `editor.js`, 0.5 MB, built once with esbuild, no server cost) is the Docs editor: undo and redo, search (Cmd-F), Cmd-B and Cmd-I, list continuation on Enter, spell check, Cmd-S to save. The preview beside it is unchanged. A toolbar adds headings, bold, italic, lists, quote, link, table, contents and footnote; a History list brings back any earlier saved version (nothing is saved until you press Save); a word count and reading time sit on the right. The page code talks to it through a small stand-in for the old text box.
- **pandoc 3.14** (`brew install pandoc`, GPL, run as a separate program for about a second, 70-110 MB): Word export when a document has pictures, footnotes, maths or `[TOC]` (otherwise the small built-in writer is used, same styles as before); Word import keeps headings, lists, tables, footnotes and pictures (pictures go to `documents/media/`). Pictures may come from `documents/` only. Without pandoc everything falls back to the old text-only behaviour.
- openpyxl, XlsxWriter and python-pptx (in `vendor/`) for Excel and PowerPoint.

## Reminders without the model

"remind me in 2 weeks to call X at 10 am" is read by plain code and saved at once, so it works while the model is unloaded, memory is short or a game is running. It needs one task and one clear time; repeats, conditions and two times in one sentence still go to the model. "remind me ..." is always a plain reminder, never a job that loads the model.

A job written as `route: FROM > TO, arrive 8:15` asks the timetable directly and needs no model either. If the model cannot start, the chat now says why instead of showing an empty answer.

Times can be written loosely, in English or Dutch: "5pm tomorrow", "in half an hour", "herinner me morgen om 9 uur aan de tandarts". A stop name that only vaguely matches ("Hogwarts") is refused instead of planned.

Set `GAME_MATCH` in `data/local.env` (e.g. `mygame[.]exe`) to unload the model while that program runs.

## Licence

[MIT](LICENSE). Bundled and downloaded third-party code keeps its own licence: see [THIRD_PARTY.md](THIRD_PARTY.md).
