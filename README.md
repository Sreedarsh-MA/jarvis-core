# JARVIS

A desktop assistant I use daily on Windows 11. It started as a chat loop and grew
into a terminal app with tools, long-term memory, voice in and out, and small MCP
servers that let the model drive local programs.

## What it does

- Talks to OpenAI, Gemini, Moonshot/Kimi, NVIDIA NIM or a local Ollama model, and can
  switch mid-session with `/model` and `/mode`.
- Calls tools: shell commands, file reads and writes, web search, browser automation
  through Playwright, window control and OCR, screen macros, GitHub, PDF and office
  file extraction.
- Remembers long-term. Notes are appended to JSONL on every `/remember`; semantic
  recall loads a Chroma collection with an ONNX MiniLM embedder lazily so startup
  stays fast.
- Speaks and listens: pyttsx3 for output, faster-whisper plus sounddevice for input.
- Has a desktop shell. `jarvis_gui.py` runs the same CLI core inside a pywebview
  window by swapping terminal I/O for queues, so slash commands and guards keep
  working unchanged.
- Exposes itself to other tools as MCP servers (`jarvis_tools/`): a CLI bridge, a
  demo server, a video toolset, and a DaVinci Resolve bridge.

## Layout

| Path | What it is |
| --- | --- |
| `jarvis.py` | the CLI core: model loop, tool dispatch, slash commands |
| `jarvis_gui.py` | pywebview window over the CLI core |
| `jarvis_tools.py` | tool implementations the model can call |
| `jarvis_memory_v2.py` | JSONL memory plus lazy Chroma semantic recall |
| `jarvis_mcp.py` | MCP client; spawns the servers listed in `JARVIS_MEMORY/mcp_servers.json` |
| `jarvis_study.py`, `jarvis_tutor.py`, `jarvis_classroom.py` | study and tutoring modes |
| `jarvis_bench.py` | small benchmark harness with saved results in JSON |
| `jarvis_tools/` | MCP servers and helper scripts |
| `Launch_JARVIS.bat`, `Launch_JARVIS_Desktop.bat` | launchers that work from any folder |

## Setup

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Fill in whichever keys you actually have in `.env` — none of the providers are
required, and the assistant falls back to a local Ollama model when no cloud key is
set. `.env` is git-ignored; only `.env.example` is tracked.

Then run `python jarvis.py`, or double-click `Launch_JARVIS.bat`. The desktop shell is
`python jarvis_gui.py` (or `Launch_JARVIS_Desktop.bat`).

## Commands

Type `/help` for the full list. The ones I use most:

```
/plan <goal>      break a task into steps before running anything
/execute          run the current plan
/browse <url>     open a page with Playwright and read it
/memory           inspect what is stored long-term
/model            switch provider or model
/offline          force the local Ollama model
/humanize <text>  rewrite text in plainer language
/classroom        guided study session
```

## Notes

- Windows only in practice: window control, OCR and macro playback use Win32 APIs.
- Voice output is pyttsx3, which uses the system voices; quality is whatever the
  machine has installed.
- The audio pipelines are CPU-bound by design. Everything here runs on an 8 GB laptop.
- Tool calls that touch the filesystem ask for confirmation unless the command is on
  the allow list. Secrets are read from the environment, never from source.
