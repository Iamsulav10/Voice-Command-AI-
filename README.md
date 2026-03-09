# J.A.R.V.I.S — Voice AI Desktop Assistant

> *Just A Rather Very Intelligent System*  |  Python 3.11+

## ✨ Features

| Feature | Details |
|---|---|
| 🎙️ Wake-word activation | "Hey Jarvis" wakes it; stays silent otherwise |
| 🧠 Claude AI brain | Full conversation with sliding-window memory |
| 🗣️ Natural TTS | pyttsx3 (offline), configurable speed/gender/volume |
| 🔌 Plugin registry | Decorator-based command system — trivial to extend |
| 🖥️ OS commands | Notepad, Calculator, Explorer, Screenshots, Shutdown |
| 🌐 Web commands | Google search, YouTube, GitHub, generic URLs |
| ⏱️ Timers | "Set a timer for 10 minutes" |
| 🕐 Date & Time | "What time is it?" / "What's today's date?" |
| 📝 Logging | File + console, configurable levels |
| ⚙️ YAML config | No code changes needed for tuning |

---

## 🚀 Quick Start

### 1. Clone / download the files

```
jarvis/
├── assistant.py        ← main script
├── requirements.txt
├── config.yaml         ← tweak personality & settings here
├── .env.example        ← copy to .env and add your API key
└── README.md
```

### 2. Install dependencies

```bash
# (recommended) create a virtual environment first
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

> **Platform notes for PyAudio:**
> - **Windows**: usually installs automatically
> - **macOS**: `brew install portaudio` first
> - **Linux**: `sudo apt install portaudio19-dev` first

### 3. Set your API key

```bash
cp .env.example .env
# Open .env and paste your Anthropic API key
```

Get a free key at: https://console.anthropic.com

### 4. Run

```bash
python assistant.py
```

Say **"Hey Jarvis"** to wake it up, then give a command.

---

## 🎤 Voice Commands

### Built-in
| Say… | Action |
|---|---|
| `"Hey Jarvis"` | Wake word |
| `"What time is it?"` | Speaks current time |
| `"What's today's date?"` | Speaks today's date |
| `"Open Notepad"` | Launches Notepad |
| `"Open Calculator"` | Launches Calculator |
| `"Open File Explorer"` | Opens file manager |
| `"Take a screenshot"` | Saves screenshot to Desktop |
| `"Open YouTube"` | Opens YouTube in browser |
| `"Search for Python tutorials"` | Googles the query |
| `"Set a timer for 5 minutes"` | Background countdown timer |
| `"What can you do?"` | Lists all commands |
| `"Clear memory"` | Resets conversation history |
| `"Goodbye"` | Puts Jarvis to sleep |
| `"Shut down"` | Initiates OS shutdown (30s delay) |

### Anything else → Claude AI
Any unrecognised phrase is sent directly to Claude, which answers using
full conversation context. Ask it anything!

---

## 🔌 Adding Your Own Commands

```python
# In assistant.py, after the registry is created:

@registry.register(
    keywords=["play music", "start music"],
    description="Play music in Spotify",
    priority=2,
)
def cmd_play_music(text: str) -> str:
    subprocess.Popen(["spotify"])   # or any media player
    return "Playing music, sir."
```

That's it — no routing tables, no switch statements.

---

## ⚙️ Configuration

Edit `config.yaml` to tune:

- **Voice** — speed, volume, gender
- **Microphone** — sensitivity thresholds
- **AI** — model, personality (system prompt), context window size
- **Features** — toggle wake word, continuous mode, AI fallback

---

## 🗂️ Project Structure

```
assistant.py
│
├── load_config()          Config loader (YAML + defaults)
├── setup_logging()        File + console logging
│
├── CommandRegistry        Decorator-based plugin system
│   └── @registry.register(keywords=[…])
│
├── SpeechEngine           pyttsx3 TTS wrapper (thread-safe)
├── Listener               SpeechRecognition STT wrapper
├── ConversationMemory     Sliding-window chat history
├── AIBrain                Claude API client
│
└── JarvisAssistant        Main orchestrator / event loop
```

---

## 🔧 Troubleshooting

| Problem | Fix |
|---|---|
| `ModuleNotFoundError: pyaudio` | See platform notes above |
| Jarvis mishears words | Raise `energy_threshold` in config.yaml |
| TTS voice wrong gender | Change `voice_gender` to `female` |
| API key error | Ensure `.env` has the correct `ANTHROPIC_API_KEY` |
| Always-listening drain | Set `wake_word_enabled: true` in config.yaml |

---

## 📄 License

MIT — do whatever you want with it. Just don't make it evil.

## Note
This is made by AI and Human It's Can Contain Error
