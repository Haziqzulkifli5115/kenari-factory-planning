import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "app"))
import kenari
import server
from kenari.guard import validate_fact
from kenari.master import Master
from kenari.parser_llm import LLMParser

M = Master(server.app.test_client().get("/master").get_json())
L = LLMParser(M, tracer=lambda e: print("  trace:", json.dumps({k: v for k, v in e.items() if k != "raw"})[:400]))
k = L.key or ""
print(f".env loaded from: {kenari.DOTENV}")
print(f"provider={L.provider} model={L.model} base={L.base} key={'set, ' + str(len(k)) + ' chars, starts ' + k[:7] if k else 'MISSING'}")
if not L.available:
    sys.exit("No LLM_API_KEY found. Put it in the .env file in the project folder.")
msg = dict(id="TEST", text="S2 reflow oven: heater zone 3 fault overnight. Technician thinks about 2 days, waiting for spare part. Oven is DOWN.",
           from_="Maintenance", channel="MES alert")
try:
    text, tin, tout = L._call(L.system, f"<today>Day 6</today>\n<message id=\"TEST\">{msg['text']}</message>\nReturn only the JSON object.")
    print(f"OK  tokens in={tin} out={tout}  options dropped for this model: {sorted(L.dropped) or 'none'}")
    print("raw answer:", text[:800])
except Exception as e:
    print("FAILED:", e)
    print("Common causes: wrong model name, key without access to that model, or (Azure) wrong LLM_BASE_URL.")
    sys.exit(1)
facts, info = L.parse(msg, 6, 25, lambda f: validate_fact(f, M, 6, 25))
print("parsed facts:", json.dumps(facts, indent=1) if facts else f"none ({info})")
