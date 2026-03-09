

# ── Standard library ──────────────────────────────────────────────
import os
import sys
import time
import logging
import threading
import subprocess
import webbrowser
import datetime
import json
import re
import queue
import signal
from pathlib import Path
from typing import Optional, Callable
from dataclasses import dataclass, field
from functools import wraps

# ── Third-party (install via requirements.txt) ───────────────────
try:
    import speech_recognition as sr
    import pyttsx3
    from anthropic import Anthropic
    from dotenv import load_dotenv
    import yaml
except ImportError as e:
    print(f"[FATAL] Missing dependency: {e}")
    print("Run:  pip install -r requirements.txt")
    sys.exit(1)


load_dotenv()  # loads .env file from cwd

BASE_DIR   = Path(__file__).parent
CONFIG_FILE = BASE_DIR / "config.yaml"
LOG_FILE    = BASE_DIR / "jarvis.log"

DEFAULT_CONFIG = {
    "assistant": {
        "name": "Jarvis",
        "wake_words": ["jarvis", "hey jarvis", "ok jarvis"],
        "voice_rate": 180,          # words per minute
        "voice_volume": 0.9,        # 0.0 – 1.0
        "voice_gender": "male",     # male | female
        "language": "en-US",
        "energy_threshold": 300,    # mic sensitivity
        "pause_threshold": 0.8,     # seconds of silence = end of phrase
        "phrase_time_limit": 15,    # max seconds per utterance
        "ambient_duration": 1,      # seconds for noise calibration
    },
    "ai": {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 512,
        "temperature": 0.7,
        "context_window": 20,       # messages kept in memory
        "system_prompt": (
            "You are Jarvis, a witty, concise, and highly capable AI desktop assistant. "
            "You help the user with tasks on their computer and answer questions intelligently. "
            "Keep responses SHORT (1-3 sentences) since they will be spoken aloud. "
            "Never use markdown, bullet points, or special characters in responses. "
            "Be helpful, a little dry-humoured, and always address the user as 'sir' or 'ma'am'."
        ),
    },
    "features": {
        "wake_word_enabled": True,
        "ai_fallback": True,        # send unknown commands to Claude
        "sound_effects": False,     # play chime on activation
        "log_conversations": True,
    },
}


def load_config() -> dict:
    """Merge config.yaml (if present) with defaults."""
    cfg = DEFAULT_CONFIG.copy()
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "r") as f:
            user_cfg = yaml.safe_load(f) or {}
        # Deep merge top-level keys
        for section, values in user_cfg.items():
            if section in cfg and isinstance(cfg[section], dict):
                cfg[section].update(values)
            else:
                cfg[section] = values
    return cfg


def setup_logging(log_file: Path) -> logging.Logger:
    logger = logging.getLogger("jarvis")
    logger.setLevel(logging.DEBUG)

    fmt = logging.Formatter(
        "%(asctime)s  [%(levelname)-8s]  %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # File handler (full debug)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    # Console handler (info+)
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


@dataclass
class Command:
    """Represents a registered voice command."""
    name: str
    keywords: list[str]
    handler: Callable
    description: str
    priority: int = 10   # lower = checked first

    def matches(self, text: str) -> bool:
        text_lower = text.lower()
        return any(kw in text_lower for kw in self.keywords)


class CommandRegistry:
    """Stores and dispatches all registered commands."""

    def __init__(self):
        self._commands: list[Command] = []

    def register(
        self,
        keywords: list[str],
        description: str = "",
        priority: int = 10,
    ):
        """Decorator to register a function as a voice command."""
        def decorator(func: Callable):
            cmd = Command(
                name=func.__name__,
                keywords=keywords,
                handler=func,
                description=description,
                priority=priority,
            )
            self._commands.append(cmd)
            self._commands.sort(key=lambda c: c.priority)

            @wraps(func)
            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)
            return wrapper
        return decorator

    def dispatch(self, text: str) -> Optional[str]:
        """
        Find and run the first matching command.
        Returns the command's response string, or None if no match.
        """
        for cmd in self._commands:
            if cmd.matches(text):
                logging.getLogger("jarvis").debug(
                    f"Dispatching command '{cmd.name}' for text: {text!r}"
                )
                return cmd.handler(text)
        return None

    def list_commands(self) -> list[dict]:
        return [
            {"name": c.name, "keywords": c.keywords, "description": c.description}
            for c in self._commands
        ]




class SpeechEngine:
    """Wraps pyttsx3 TTS engine with thread-safe speak queue."""

    def __init__(self, config: dict):
        self.cfg   = config
        self._engine = pyttsx3.init()
        self._lock   = threading.Lock()
        self._setup_voice()

    def _setup_voice(self):
        e   = self._engine
        cfg = self.cfg["assistant"]
        e.setProperty("rate",   cfg["voice_rate"])
        e.setProperty("volume", cfg["voice_volume"])

        # Choose voice by gender preference
        voices = e.getProperty("voices")
        target = cfg["voice_gender"].lower()
        for v in voices:
            if target in v.name.lower() or target in (v.gender or "").lower():
                e.setProperty("voice", v.id)
                break
        else:
            if voices:
                e.setProperty("voice", voices[0].id)

    def speak(self, text: str):
        """Speak text (blocking, thread-safe)."""
        log = logging.getLogger("jarvis")
        log.info(f"🔊 JARVIS: {text}")
        with self._lock:
            self._engine.say(text)
            self._engine.runAndWait()

    def speak_async(self, text: str):
        """Speak in a background thread (non-blocking)."""
        t = threading.Thread(target=self.speak, args=(text,), daemon=True)
        t.start()
        return t


class Listener:
    """Wraps SpeechRecognition for robust microphone input."""

    def __init__(self, config: dict):
        self.cfg = config["assistant"]
        self.recognizer = sr.Recognizer()
        self.recognizer.energy_threshold  = self.cfg["energy_threshold"]
        self.recognizer.pause_threshold   = self.cfg["pause_threshold"]
        self.recognizer.dynamic_energy_threshold = True
        self.mic = sr.Microphone()
        self.lang = self.cfg["language"]
        self._calibrated = False

    def calibrate(self):
        """One-time ambient noise calibration."""
        log = logging.getLogger("jarvis")
        log.info("🎙️  Calibrating microphone for ambient noise…")
        with self.mic as source:
            self.recognizer.adjust_for_ambient_noise(
                source, duration=self.cfg["ambient_duration"]
            )
        self._calibrated = True
        log.info(f"✅  Mic calibrated. Energy threshold: {self.recognizer.energy_threshold:.0f}")

    def listen_once(self) -> Optional[str]:
        """
        Listen for one utterance.
        Returns recognised text (lowercase) or None on failure.
        """
        log = logging.getLogger("jarvis")
        try:
            with self.mic as source:
                audio = self.recognizer.listen(
                    source,
                    phrase_time_limit=self.cfg["phrase_time_limit"],
                )
            text = self.recognizer.recognize_google(
                audio, language=self.lang
            ).lower().strip()
            log.info(f"🎤  Heard: {text!r}")
            return text

        except sr.WaitTimeoutError:
            log.debug("Listener timed out (silence).")
        except sr.UnknownValueError:
            log.debug("Could not understand audio.")
        except sr.RequestError as e:
            log.warning(f"STT service error: {e}")
        except Exception as e:
            log.error(f"Unexpected listener error: {e}")
        return None



class ConversationMemory:
    """Maintains a sliding-window message history for Claude."""

    def __init__(self, max_messages: int = 20):
        self.max_messages = max_messages
        self._history: list[dict] = []

    def add(self, role: str, content: str):
        self._history.append({"role": role, "content": content})
        # Keep only the last N messages (always keep pairs)
        if len(self._history) > self.max_messages:
            self._history = self._history[-self.max_messages:]

    def get(self) -> list[dict]:
        return list(self._history)

    def clear(self):
        self._history.clear()
        logging.getLogger("jarvis").info("🧠  Conversation memory cleared.")

    def summary(self) -> str:
        return f"{len(self._history)} messages in context."




class AIBrain:
    """Claude-powered conversational AI with memory."""

    def __init__(self, config: dict, memory: ConversationMemory):
        api_key = os.getenv("ANTHROPIC_API_KEY")
        if not api_key:
            raise EnvironmentError(
                "ANTHROPIC_API_KEY not set. Add it to your .env file."
            )
        self.client   = Anthropic(api_key=api_key)
        self.cfg      = config["ai"]
        self.memory   = memory
        self.log      = logging.getLogger("jarvis")

    def think(self, user_input: str) -> str:
        """Send user_input to Claude, return spoken response."""
        self.memory.add("user", user_input)

        try:
            response = self.client.messages.create(
                model      = self.cfg["model"],
                max_tokens = self.cfg["max_tokens"],
                system     = self.cfg["system_prompt"],
                messages   = self.memory.get(),
            )
            reply = response.content[0].text.strip()

        except Exception as e:
            self.log.error(f"Claude API error: {e}")
            reply = "I encountered an issue reaching my AI core. Please check your API key and connection."

        self.memory.add("assistant", reply)
        self.log.debug(f"Claude reply: {reply!r}")
        return reply



registry = CommandRegistry()



@registry.register(
    keywords=["open notepad", "launch notepad", "start notepad"],
    description="Open Windows Notepad",
    priority=1,
)
def cmd_open_notepad(_text: str) -> str:
    subprocess.Popen("notepad.exe")
    return "Opening Notepad for you, sir."


@registry.register(
    keywords=["open calculator", "launch calculator"],
    description="Open system calculator",
    priority=1,
)
def cmd_open_calculator(_text: str) -> str:
    if sys.platform == "win32":
        subprocess.Popen("calc.exe")
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "Calculator"])
    else:
        subprocess.Popen(["gnome-calculator"])
    return "Calculator is open."


@registry.register(
    keywords=["open file explorer", "open explorer", "show files"],
    description="Open file manager",
    priority=1,
)
def cmd_open_explorer(_text: str) -> str:
    if sys.platform == "win32":
        subprocess.Popen("explorer.exe")
    elif sys.platform == "darwin":
        subprocess.Popen(["open", Path.home()])
    else:
        subprocess.Popen(["xdg-open", Path.home()])
    return "Opening file explorer."


@registry.register(
    keywords=["take screenshot", "capture screen", "screenshot"],
    description="Take a screenshot",
    priority=1,
)
def cmd_screenshot(_text: str) -> str:
    try:
        import PIL.ImageGrab as ImageGrab
        ts   = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path = Path.home() / "Desktop" / f"screenshot_{ts}.png"
        img  = ImageGrab.grab()
        img.save(path)
        return f"Screenshot saved to your Desktop as screenshot_{ts}.png"
    except ImportError:
        return "Screenshot requires Pillow. Run: pip install Pillow"
    except Exception as e:
        return f"Could not take screenshot: {e}"


@registry.register(
    keywords=["shut down", "shutdown computer", "turn off computer"],
    description="Shutdown the computer",
    priority=1,
)
def cmd_shutdown(_text: str) -> str:
    if sys.platform == "win32":
        os.system("shutdown /s /t 30")
    else:
        os.system("shutdown -h +1")
    return "Initiating shutdown in 30 seconds. Say 'cancel shutdown' to abort."


@registry.register(
    keywords=["cancel shutdown", "abort shutdown", "stop shutdown"],
    description="Cancel a pending shutdown",
    priority=1,
)
def cmd_cancel_shutdown(_text: str) -> str:
    if sys.platform == "win32":
        os.system("shutdown /a")
    else:
        os.system("shutdown -c")
    return "Shutdown cancelled. Phew."



@registry.register(
    keywords=["open youtube", "go to youtube", "launch youtube"],
    description="Open YouTube",
    priority=2,
)
def cmd_youtube(_text: str) -> str:
    webbrowser.open("https://www.youtube.com")
    return "Opening YouTube."


@registry.register(
    keywords=["open google", "go to google", "search google"],
    description="Open Google or search it",
    priority=2,
)
def cmd_google(text: str) -> str:
    query_match = re.search(r"(?:search google for|google)\s+(.+)", text)
    if query_match:
        query = query_match.group(1).strip()
        webbrowser.open(f"https://www.google.com/search?q={query.replace(' ', '+')}")
        return f"Searching Google for: {query}"
    webbrowser.open("https://www.google.com")
    return "Opening Google."


@registry.register(
    keywords=["search for", "look up", "find information on"],
    description="Web search",
    priority=3,
)
def cmd_search(text: str) -> str:
    patterns = [
        r"search for (.+)",
        r"look up (.+)",
        r"find information on (.+)",
        r"find (.+) online",
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            query = m.group(1).strip()
            webbrowser.open(f"https://www.google.com/search?q={query.replace(' ', '+')}")
            return f"Searching for {query}."
    return "What would you like me to search for?"


@registry.register(
    keywords=["open github", "go to github"],
    description="Open GitHub",
    priority=2,
)
def cmd_github(_text: str) -> str:
    webbrowser.open("https://github.com")
    return "Opening GitHub."


@registry.register(
    keywords=["what time is it", "current time", "tell me the time", "what's the time"],
    description="Speak the current time",
    priority=1,
)
def cmd_time(_text: str) -> str:
    now = datetime.datetime.now()
    return f"It's {now.strftime('%I:%M %p')}."


@registry.register(
    keywords=["what's the date", "what date is it", "today's date", "current date"],
    description="Speak today's date",
    priority=1,
)
def cmd_date(_text: str) -> str:
    now = datetime.datetime.now()
    return f"Today is {now.strftime('%A, %B %d, %Y')}."


@registry.register(
    keywords=["set a timer", "set timer", "timer for", "remind me in"],
    description="Set a countdown timer",
    priority=2,
)
def cmd_set_timer(text: str) -> str:
    # Extract minutes from phrases like "timer for 5 minutes"
    m = re.search(r"(\d+)\s*(minute|min|second|sec|hour|hr)", text)
    if not m:
        return "I couldn't figure out the duration. Please say something like 'set a timer for 5 minutes'."

    amount = int(m.group(1))
    unit   = m.group(2).lower()

    seconds = amount
    if "min" in unit: seconds = amount * 60
    elif "hour" in unit or "hr" in unit: seconds = amount * 3600

    unit_label = "seconds" if "sec" in unit else ("minutes" if "min" in unit else "hours")

    def _timer_thread():
        time.sleep(seconds)
        # Re-use the global speech engine if available
        try:
            _global_engine.speak(f"Sir, your {amount} {unit_label} timer is up!")
        except Exception:
            print(f"\n[TIMER] ⏰  {amount} {unit_label} timer is done!")

    t = threading.Thread(target=_timer_thread, daemon=True)
    t.start()
    return f"Timer set for {amount} {unit_label}. I'll let you know."



@registry.register(
    keywords=["what can you do", "list commands", "help", "what are your commands"],
    description="List available commands",
    priority=1,
)
def cmd_help(_text: str) -> str:
    cmds = registry.list_commands()
    names = ", ".join(c["name"].replace("cmd_", "").replace("_", " ") for c in cmds)
    return (
        f"I have {len(cmds)} built-in commands including: {names}. "
        "For anything else, I'll use my AI brain."
    )


@registry.register(
    keywords=["clear memory", "forget everything", "reset conversation"],
    description="Clear conversation memory",
    priority=1,
)
def cmd_clear_memory(_text: str) -> str:
    # Memory cleared by assistant.py loop directly
    return "__CLEAR_MEMORY__"   # sentinel handled in main loop


@registry.register(
    keywords=["who are you", "what are you", "introduce yourself"],
    description="Self-introduction",
    priority=1,
)
def cmd_intro(_text: str) -> str:
    return (
        "I am Jarvis — Just A Rather Very Intelligent System. "
        "Your personal AI assistant, at your service."
    )


@registry.register(
    keywords=["goodbye", "bye jarvis", "shut up", "go to sleep", "stop listening"],
    description="Put Jarvis into sleep mode",
    priority=1,
)
def cmd_sleep(_text: str) -> str:
    return "__SLEEP__"   # sentinel handled in main loop



_global_engine: Optional["SpeechEngine"] = None


class JarvisAssistant:
    """Top-level orchestrator that wires all components together."""

    def __init__(self):
        self.cfg     = load_config()
        self.log     = setup_logging(LOG_FILE)
        self.memory  = ConversationMemory(self.cfg["ai"]["context_window"])
        self.tts     = SpeechEngine(self.cfg)
        self.stt     = Listener(self.cfg)
        self.brain   = AIBrain(self.cfg, self.memory)
        self._awake  = False
        self._running = True

        # Expose engine globally so timers can speak
        global _global_engine
        _global_engine = self.tts

        # Graceful Ctrl-C shutdown
        signal.signal(signal.SIGINT, self._handle_exit)

    # ── Helpers ──────────────────────────────────────────────────

    def _say(self, text: str):
        self.tts.speak(text)

    def _handle_exit(self, *_):
        self.log.info("Received interrupt signal.")
        self._running = False
        self._say("Shutting down. Goodbye, sir.")
        sys.exit(0)

    def _is_wake_word(self, text: str) -> bool:
        wake_words = self.cfg["assistant"]["wake_words"]
        return any(ww in text for ww in wake_words)

    def _process(self, text: str):
        """Route text through command registry, then AI fallback."""

        # 1. Handle built-in commands
        response = registry.dispatch(text)

        # 2. Handle sentinels
        if response == "__CLEAR_MEMORY__":
            self.memory.clear()
            self._say("Memory cleared. Fresh start, sir.")
            return

        if response == "__SLEEP__":
            self._awake = False
            self._say("Going to sleep. Call me when you need me, sir.")
            return

        # 3. Matched a real command
        if response:
            self._say(response)
            return

        # 4. AI fallback
        if self.cfg["features"]["ai_fallback"]:
            self._say("Let me think…")
            ai_response = self.brain.think(text)
            self._say(ai_response)
        else:
            self._say("I don't have a command for that yet, sir.")

    # ── Main loop ────────────────────────────────────────────────

    def run(self):
        name = self.cfg["assistant"]["name"]
        self.log.info(f"{'─'*60}")
        self.log.info(f"  {name} Assistant starting up…")
        self.log.info(f"{'─'*60}")

        # Calibrate microphone
        self.stt.calibrate()

        use_wake_word = self.cfg["features"]["wake_word_enabled"]
        wake_words    = self.cfg["assistant"]["wake_words"]

        self._say(
            f"Initialisation complete. "
            f"{'Say ' + wake_words[0].title() + ' to activate me.' if use_wake_word else 'I am listening.'}"
        )

        while self._running:
            text = self.stt.listen_once()
            if not text:
                continue

            # ── Wake-word mode ────────────────────────────────
            if use_wake_word:
                if not self._awake:
                    if self._is_wake_word(text):
                        self._awake = True
                        self._say("Yes sir, I'm listening.")
                    # else: silently ignore (user didn't say wake word)
                else:
                    # Already awake — process the command
                    self._process(text)
                    # Auto-sleep after one command (set to False for
                    # continuous mode — leave True for privacy/battery)
                    self._awake = False

            # ── Continuous mode (no wake word) ────────────────
            else:
                self._process(text)


# ─────────────────────────────────────────────────────────────────
#  ENTRY POINT
# ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    assistant = JarvisAssistant()
    assistant.run()
