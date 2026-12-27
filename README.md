# Lunoriy Chat

Several Claude and ChatGPT accounts in one native window for Linux. GTK 4 and Python; only the pages of ChatGPT's Dot and of the cloud are shown in a web view.

![Chat](images/chat.jpg)

![Workspace](images/workspace.jpg)

The pictures show an invented conversation.

## What it does

- Claude accounts run through the official `claude` program, ChatGPT accounts through `codex`, which comes with the official ChatGPT app. Each added account has its own folder with its own sign-in below `~/.local/share/lunoriy-chat/accounts`; the logins this computer already has can be used as they are.
- Three modes, chosen at the top. **Chat**: only web search, no files, no commands. **Research**: many searches, a report with links. **Code / Codex**: works in a project folder with the tools, skills, commands and settings of Claude Code or Codex.
- In code mode the shield below the message says what may happen without asking. Everything else waits for a click. Full access has to be confirmed and counts for one chat only.
- `/` lists commands and skills with a preview, `@` lists the files of the project.
- The workspace on the right (Ctrl+P) shows pictures, PDF, Word, Excel, PowerPoint, OpenDocument, CSV, Markdown, code, videos and folders. Drop files on it, or click files and code in a chat.
- Chats live in `~/.local/share/lunoriy-chat/chats.db`, not on claude.ai or chatgpt.com.
- Usage counts towards the limits of the plan of that account.

Keys: Enter send, Shift+Enter new line, Esc stop, Ctrl+N new chat, Ctrl+F search, Ctrl+M model and effort, Ctrl+P workspace, Ctrl+1…9 account, F9 sidebar.

## Install
```sh
sudo pacman -S python-gobject libadwaita webkitgtk-6.0   # Arch Linux
git clone https://github.com/Lunoriy/lunoriy-chat.git && cd lunoriy-chat
./install.sh            # ./install.sh --remove takes it away again, chats and sign-ins stay
```
Needs [Claude Code](https://claude.com/claude-code) for Claude accounts and `codex` or the ChatGPT app for ChatGPT accounts. You sign in with your own accounts on the pages of Anthropic and OpenAI; the app never sees a password. The blur behind the window comes from a desktop that provides it, such as [liquid-glass](https://github.com/Lunoriy/liquid-glass); elsewhere the window is dark.

`python3 -m lunoriychat.limits` prints what is left of every account as JSON; [Lunoriy Deck](https://github.com/Lunoriy/lunoriy-deck) shows it on a Stream Deck.

## For developers
[PROTOCOL.md](PROTOCOL.md) describes how the window talks to a service. Tests: `tests/test_parts.py`, `tests/ui.py <folder>`, `tests/ui_code.py <folder>`, `tests/smooth.py` for the motion of the slider (stand-ins, no account needed).

MIT, see [LICENSE](LICENSE). Not affiliated with Anthropic or OpenAI; names and logos belong to their owners.
