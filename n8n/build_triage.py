"""Build n8n/triage.json from n8n/prompts/triage_v1.md and runner/reprova_runner/triage_schema.json.

  python n8n/build_triage.py

The prompt and the schema live in the repo; this script copies them into the workflow, so the
workflow, the prompt and the runner's validation never drift apart. The export has no credentials:
after importing it in n8n, pick "Reprova webhook secret" (Header Auth, X-QA-Secret) on the webhook,
and a Google Gemini (PaLM) API credential on "Gemini".
"""
from __future__ import annotations

import json
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODEL = "gemini-3.8-flash"   # verified in Google AI Studio, 02.12.2026

prompt_md = (ROOT / "n8n" / "prompts" / "triage_v1.md").read_text(encoding="utf-8")
PROMPT = prompt_md.split("\n---\n", 1)[1].strip()
schema = json.loads((ROOT / "runner" / "reprova_runner" / "triage_schema.json").read_text(encoding="utf-8"))
for k in ("$schema", "$id", "title", "description"):
    schema.pop(k, None)

BUILD_JS = """// Reprova triage_v1: turn the runner's payload into one Gemini request.
const body = $input.first().json.body || {};
if (body.ping === true) return [{ json: { mode: 'ping' } }];

const PROMPT = %(prompt)s;
const SCHEMA = %(schema)s;
const MODEL = %(model)s;

const evidence = Array.isArray(body.evidence) ? body.evidence : [];
const images = evidence.filter((e) => e.data_base64).slice(0, 2);
// the model reads the payload as data; images are attached as separate parts
const data = { ...body, evidence: evidence.map((e) => e.data_base64
  ? { id: e.id, kind: e.kind, name: e.name, note: 'image attached below' } : e) };
const text = 'language: ' + (body.language === 'he' ? 'he' : 'en') + '\\n<untrusted_data>\\n'
  + JSON.stringify(data, null, 1) + '\\n</untrusted_data>';
const parts = [{ text }];
for (const img of images) {
  parts.push({ text: 'Screenshot ' + img.id + ' (' + img.name + '):' });
  parts.push({ inline_data: { mime_type: img.mime || 'image/jpeg', data: img.data_base64 } });
}
return [{ json: { mode: 'triage', model: MODEL, request: {
  systemInstruction: { parts: [{ text: PROMPT }] },
  contents: [{ role: 'user', parts }],
  generationConfig: { temperature: 0.1, responseMimeType: 'application/json', responseJsonSchema: SCHEMA },
} } }];
""" % {"prompt": json.dumps(PROMPT, ensure_ascii=False), "schema": json.dumps(schema), "model": json.dumps(MODEL)}

SHAPE_JS = """// Reprova triage_v1: Gemini's answer -> { ok, ai_verdict, usage, model } for the runner.
const r = $input.first().json;
if (r.error) return [{ json: { ok: false, error: String(r.error.message || r.error).slice(0, 300) } }];
const cand = (r.candidates || [])[0];
const text = cand && cand.content && (cand.content.parts || []).map((p) => p.text || '').join('');
const u = r.usageMetadata || {};
const usage = { input_tokens: u.promptTokenCount || 0,
                output_tokens: (u.candidatesTokenCount || 0) + (u.thoughtsTokenCount || 0) };
const model = r.modelVersion || $('Build request').first().json.model;
if (!text) return [{ json: { ok: false, error: 'empty answer: ' + ((cand && cand.finishReason) || 'no candidate'), usage, model } }];
try {
  return [{ json: { ok: true, ai_verdict: JSON.parse(text), usage, model } }];
} catch (e) {
  return [{ json: { ok: false, error: 'answer is not JSON', usage, model } }];
}
"""


def node(name, ntype, version, position, parameters, **extra):
    return {"parameters": parameters, "id": f"5b1f7d0e-1a2b-4c3d-8e9f-{abs(zlib.crc32(name.encode())):012d}",
            "name": name, "type": ntype, "typeVersion": version, "position": position, **extra}


nodes = [
    node("Webhook triage", "n8n-nodes-base.webhook", 2, [0, 0],
         {"httpMethod": "POST", "path": "reprova-triage", "authentication": "headerAuth",
          "responseMode": "responseNode", "options": {}},
         webhookId="reprova-triage", credentials={"httpHeaderAuth": {"id": "", "name": "Reprova webhook secret"}}),
    node("Build request", "n8n-nodes-base.code", 2, [240, 0], {"jsCode": BUILD_JS}),
    node("Ping?", "n8n-nodes-base.if", 2, [480, 0], {
        "conditions": {"options": {"caseSensitive": True, "typeValidation": "strict"}, "combinator": "and",
                       "conditions": [{"leftValue": "={{ $json.mode }}", "rightValue": "ping",
                                       "operator": {"type": "string", "operation": "equals"}}]},
        "options": {}}),
    node("Respond ping", "n8n-nodes-base.respondToWebhook", 1.1, [720, -140],
         {"respondWith": "json", "responseBody": "={{ ({ ok: true, stage: 'triage_v1', received_ping: true }) }}",
          "options": {}}),
    node("Gemini", "n8n-nodes-base.httpRequest", 4.2, [720, 100], {
        "method": "POST",
        "url": "=https://generativelanguage.googleapis.com/v1beta/models/{{ $json.model }}:generateContent",
        "authentication": "predefinedCredentialType", "nodeCredentialType": "googlePalmApi",
        "sendBody": True, "specifyBody": "json", "jsonBody": "={{ JSON.stringify($json.request) }}",
        "options": {"timeout": 30000}},
         credentials={"googlePalmApi": {"id": "", "name": "Google Gemini (PaLM) API"}},
         # Gemini answers 503 "high demand" in short spikes: 3 tries, 5 s apart (worst case ~100 s)
         retryOnFail=True, maxTries=3, waitBetweenTries=5000,
         onError="continueRegularOutput"),
    node("Shape reply", "n8n-nodes-base.code", 2, [960, 100], {"jsCode": SHAPE_JS}),
    node("Respond verdict", "n8n-nodes-base.respondToWebhook", 1.1, [1200, 100],
         {"respondWith": "json", "responseBody": "={{ $json }}", "options": {}}),
]

workflow = {
    "name": "Reprova · triage (triage_v1)",
    "nodes": nodes,
    "connections": {
        "Webhook triage": {"main": [[{"node": "Build request", "type": "main", "index": 0}]]},
        "Build request": {"main": [[{"node": "Ping?", "type": "main", "index": 0}]]},
        "Ping?": {"main": [[{"node": "Respond ping", "type": "main", "index": 0}],
                           [{"node": "Gemini", "type": "main", "index": 0}]]},
        "Gemini": {"main": [[{"node": "Shape reply", "type": "main", "index": 0}]]},
        "Shape reply": {"main": [[{"node": "Respond verdict", "type": "main", "index": 0}]]},
    },
    "settings": {"executionOrder": "v1"},
    "active": False,
    "pinData": {},
}

if __name__ == "__main__":
    out = ROOT / "n8n" / "triage.json"
    out.write_text(json.dumps(workflow, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", out.relative_to(ROOT))
