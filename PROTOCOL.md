# How the window talks to a service

`engine.py` holds the base class, `claude.py` and `codex.py` one service each, `app.py` the window. Everything the window gets arrives on the main loop (`later`).

`send(chat, words, files, before, on)`: `chat` is a row of the table with
- `mode`: `chat`, `code` or `research`
- `access`: one of the ids of `access(mode)`; empty means the first one
- `folder`: the project folder for `code` (may be empty: then the engine uses `room`)
- `id`, `remote`, `model`, `effort` as before

`on(kind, value)`; besides `text`, `note`, `remote`, `done`, `lost`:
- `step`: something the service does. `{"id", "kind": "command|edit|read|search|agent|tool", "title": short English line, "detail": command or path, "state": "running|done|failed|denied", "output": text so far, "diff": unified diff or "", "files": [absolute paths that were written]}`. Sent again with the same id when it changes, always complete.
  Helper agents: a step of kind `agent` has `title` (short description), `name` (type of agent), `detail` (its task), `output` (final report as Markdown). What it does itself comes as steps with `"parent"`: id of that agent step. Its text never goes into `text`.
- `ask`: the service waits for the user. `{"id", "kind": "command|edit|tool|plan|question", "title", "detail", "diff", "reason", "choices": [{"id", "name", "look": "yes|always|no"}], "questions": [{"id", "title", "text", "many": bool, "options": [{"name", "about"}]}]}`. `questions` only for `question`.
- `asked`: id of an ask that is settled or withdrawn.
- `todo`: `[{"text", "state": "open|now|done"}]`, the whole plan each time.

`reply(chat_id, ask_id, choice, note="", answers=None)` answers an ask; `answers` is `{question id: [option names or own text]}`.

`modes`, `access(mode)` and `commands(folder, got)` are described in `engine.py`. In `text`, only the words for the user, never tool output. `stop(chat_id)` also withdraws open asks.

Rules: `chat` and `research` never get access to files or commands. `full` is only used when the row says so. When something unknown asks for permission, the answer is no. Nothing about a permission is decided by an engine on its own.

- `room` (tokens used, tokens that fit): how full the context window of the conversation is; comes when it changes.
