"""Write n8n/run-finished.json from n8n/run-finished.sdk.js (the source the live workflow was made from).

  python n8n/export_run_finished.py

The export has no credentials and no address: after importing it in n8n, pick "Reprova webhook
secret" (Header Auth, X-QA-Secret) on the webhook, connect a Gmail credential on "Send email", and
replace RECIPIENT_PLACEHOLDER with the test address. The recipient lives only in n8n.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
src = (HERE / "run-finished.sdk.js").read_text(encoding="utf-8")
js = re.search(r"const BUILD_JS = `(.*?)`;", src, re.S).group(1)
js = js.replace("\\\\", "\\")   # template literal escapes -> the code n8n stores


def node(name, type_, version, pos, params, **extra):
    return {"name": name, "type": type_, "typeVersion": version, "position": pos, "parameters": params, **extra}


wf = {
    "name": "Reprova · run-finished (F30)",
    "nodes": [
        node("Webhook run-finished", "n8n-nodes-base.webhook", 2.2, [0, 96],
             {"httpMethod": "POST", "path": "reprova-run-finished", "authentication": "headerAuth",
              "responseMode": "responseNode", "options": {}},
             webhookId="reprova-run-finished",
             credentials={"httpHeaderAuth": {"id": "", "name": "Reprova webhook secret"}}),
        node("Build email", "n8n-nodes-base.code", 2, [224, 96],
             {"mode": "runOnceForAllItems", "language": "javaScript", "jsCode": js}),
        node("Ping?", "n8n-nodes-base.if", 2.2, [448, 96],
             {"conditions": {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict"},
                             "conditions": [{"leftValue": "={{ $json.mode }}",
                                             "operator": {"type": "string", "operation": "equals"},
                                             "rightValue": "ping"}],
                             "combinator": "and"}}),
        node("Respond ping", "n8n-nodes-base.respondToWebhook", 1.5, [672, 0],
             {"respondWith": "json",
              "responseBody": "{\"ok\": true, \"stage\": \"run-finished\", \"received_ping\": true}", "options": {}}),
        node("Send email", "n8n-nodes-base.gmail", 2.2, [672, 192],
             {"resource": "message", "operation": "send", "sendTo": "RECIPIENT_PLACEHOLDER",
              "subject": "={{ $json.subject }}", "emailType": "html", "message": "={{ $json.html }}",
              "options": {"appendAttribution": False, "senderName": "Reprova"}},
             credentials={"gmailOAuth2": {"id": "", "name": "Gmail"}}),
        node("Respond sent", "n8n-nodes-base.respondToWebhook", 1.5, [896, 192],
             {"respondWith": "json", "responseBody": "{\"ok\": true, \"sent\": true}", "options": {}}),
    ],
    "connections": {
        "Webhook run-finished": {"main": [[{"node": "Build email", "type": "main", "index": 0}]]},
        "Build email": {"main": [[{"node": "Ping?", "type": "main", "index": 0}]]},
        "Ping?": {"main": [[{"node": "Respond ping", "type": "main", "index": 0}],
                           [{"node": "Send email", "type": "main", "index": 0}]]},
        "Send email": {"main": [[{"node": "Respond sent", "type": "main", "index": 0}]]},
    },
    "settings": {"executionOrder": "v1"},
}
out = HERE / "run-finished.json"
out.write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print("wrote", out)
