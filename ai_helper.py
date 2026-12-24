"""Ask an AI model a question from your bot.

Set it up once:   python ai_helper.py
Then in bot.py:   from ai_helper import ask_ai
                  answer = ask_ai("Reply with one short sentence: ...")

ask_ai returns text, or None if the AI is not set up, too slow or broken.
ALWAYS have a plain Python answer ready for None.
"""
import getpass
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

SETTINGS = Path(__file__).with_name(".env")  # holds your secret key: never share or upload this file
PROVIDERS = {
    "1": ("Google Gemini (recommended, free key from https://aistudio.google.com/apikey)",
          "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite"),
    "2": ("Groq (free key from https://console.groq.com/keys, low daily limit)",
          "https://api.groq.com/openai/v1", "openai/gpt-oss-20b"),
    "3": ("The finals server (organizers will tell you when)", None, "finals"),
}


def _settings():
    """Values from the .env file; real environment variables win."""
    values = {}
    if SETTINGS.exists():
        for line in SETTINGS.read_text("utf-8-sig").splitlines():
            name, equals, value = line.partition("=")
            if equals and not name.startswith("#"):
                values[name.strip()] = value.strip().strip("\"'")
    return {**values, **{k: v for k, v in os.environ.items() if k.startswith("AI_")}}


def _call(prompt, settings, timeout):
    body = {"model": settings["AI_MODEL"], "messages": [{"role": "user", "content": prompt}], "max_tokens": 300}
    if "gpt-oss" in body["model"]:
        body["reasoning_effort"] = "low"  # otherwise it can spend the whole reply thinking
    request = urllib.request.Request(
        settings["AI_BASE_URL"].rstrip("/") + "/chat/completions", json.dumps(body).encode(),
        {"Authorization": f"Bearer {settings['AI_API_KEY']}", "Content-Type": "application/json",
         "User-Agent": "syndicate-bot/1.0"})  # some providers block Python's default name
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)["choices"][0]["message"]["content"].strip()


def _explain(error):
    if isinstance(error, urllib.error.HTTPError):
        detail = error.read().decode(errors="replace")[:300]
        if error.code in (401, 403) or "API key" in detail:
            return "the API key was not accepted. Run python ai_helper.py again and paste it carefully"
        if error.code == 429:
            return "you have used up your free requests for now. Wait a minute, or until tomorrow"
        return f"the AI service answered with error {error.code}: {detail}"
    if "CERTIFICATE_VERIFY_FAILED" in str(error):
        return ("Python cannot check security certificates. On a Mac, open Applications, then your Python folder, "
                "and double-click 'Install Certificates.command'")
    if isinstance(error, (urllib.error.URLError, TimeoutError)):
        return f"could not reach the AI service, or it was too slow ({getattr(error, 'reason', error)})"
    return f"the AI sent back something unexpected ({error!r})"


def ask_ai(prompt, seconds=2.0):
    """The AI's reply as text, or None. Never takes longer than `seconds` and never crashes."""
    settings = _settings()
    if settings.get("AI_OFF") or not all(settings.get(k) for k in ("AI_BASE_URL", "AI_API_KEY", "AI_MODEL")):
        return None
    result = {}

    def work():
        try:
            result["text"] = _call(prompt, settings, seconds)
        except Exception as error:
            result["problem"] = _explain(error)

    # A thread, because network timeouts alone do not limit the total time.
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(seconds)
    if not result.get("text"):
        print(f"[AI] No answer: {result.get('problem', 'too slow')}. Using plain Python instead.")
    return result.get("text") or None


def setup():
    print("Which AI do you want to use?")
    for number, (label, _, _) in PROVIDERS.items():
        print(f"  {number}. {label}")
    choice = input("Type 1, 2 or 3 and press Enter: ").strip()
    while choice not in PROVIDERS:
        choice = input("Please type 1, 2 or 3: ").strip()
    _, url, model = PROVIDERS[choice]
    if url is None:
        url = f"http://{input('Server IP address: ').strip()}:8000/v1"
        prompt = "Your team token (it stays hidden as you paste): "
    else:
        prompt = "Paste your API key (it stays hidden as you paste), then press Enter: "
    key = getpass.getpass(prompt).strip()
    SETTINGS.write_text(f"AI_BASE_URL={url}\nAI_API_KEY={key}\nAI_MODEL={model}\n", encoding="utf-8")

    print("Testing...")
    start = time.time()
    try:
        reply = _call("Say hello in five words.", _settings(), 20)
    except Exception as error:
        raise SystemExit(f"It did not work: {_explain(error)}.")
    took = time.time() - start
    print(f"It works! The AI said: {reply}\nIt took {took:.1f} seconds.")
    if took > 2:
        print("That is slow for a match, where ask_ai gives up after 2 seconds. Try again on better Wi-Fi.")


if __name__ == "__main__":
    try:
        setup()
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. Nothing else was changed.")
