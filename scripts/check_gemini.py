"""Quick check that the Gemini key in .env works and billing is on. Costs a fraction of a cent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import settings  # noqa: E402

from google import genai  # noqa: E402

if not settings.gemini_api_key:
    sys.exit("GEMINI_API_KEY is empty in .env")

client = genai.Client(api_key=settings.gemini_api_key)
try:
    r = client.models.generate_content(model=settings.gemini_model, contents="Reply with the single word: ok")
    print(f"Gemini OK  model={settings.gemini_model}  reply={r.text.strip()!r}  tokens={r.usage_metadata.total_token_count}")
except Exception as e:
    msg = str(e)
    print("Gemini FAILED:", msg[:500])
    if "API_KEY_INVALID" in msg or "API key not valid" in msg:
        print("-> The key is wrong. Copy it again from https://aistudio.google.com/api-keys into .env")
    elif "NOT_FOUND" in msg or "not found" in msg.lower():
        flash = [m.name for m in client.models.list() if "flash" in m.name]
        print("-> Model name not available. Flash models on this key:", ", ".join(flash[:10]))
        print("   Put one of them in GEMINI_MODEL in .env")
    elif "402" in msg or "billing" in msg.lower() or "credit" in msg.lower():
        print("-> Billing/credit problem. Check https://aistudio.google.com/billing")
    sys.exit(1)
