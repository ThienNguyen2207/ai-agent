import os
import json
import ssl
import subprocess
import urllib.request
from socketserver import ThreadingMixIn
from http.server import BaseHTTPRequestHandler, HTTPServer

HOST = "ollama" + ".internal." + "amigo"
PATH = "/v1/" + "chat/completions"
API_URL = "https://" + HOST + PATH
TOKEN = os.getenv("AGENT_ACCESS_TOKEN", "no-token-yet")
LISTEN_HOST = os.getenv("AGENT_UI_HOST", "0.0.0.0")
LISTEN_PORT = int(os.getenv("AGENT_UI_PORT", "7860"))

ssl_ctx = ssl.create_default_context()
ssl_ctx.check_hostname = False
ssl_ctx.verify_mode = ssl.CERT_NONE

HTML_PAGE = """<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Ops Agent Lab</title>
  <style>
    body { font-family: sans-serif; max-width: 820px; margin: 32px auto; padding: 0 16px; }
    #log { border: 1px solid #ccc; padding: 12px; height: 420px; overflow-y: auto; white-space: pre-wrap; margin-bottom: 12px; }
    .user { color: #0b5394; margin: 8px 0; }
    .bot { color: #1e1e1e; margin: 8px 0; }
    form { display: flex; gap: 8px; }
    input { flex: 1; padding: 10px; }
    button { padding: 10px 18px; }
  </style>
</head>
<body>
  <h2>Ops Agent Lab (qwen3.5:9b)</h2>
  <div id="log"></div>
  <form id="f">
    <input id="msg" placeholder="Ask something or ask to check disk space..." autocomplete="off" />
    <button type="submit">Send</button>
  </form>
  <script>
    const log = document.getElementById("log");
    const f = document.getElementById("f");
    const msg = document.getElementById("msg");
    function append(cls, text) {
      const d = document.createElement("div");
      d.className = cls;
      d.textContent = text;
      log.appendChild(d);
      log.scrollTop = log.scrollHeight;
    }
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = msg.value.trim();
      if (!text) return;
      msg.value = "";
      append("user", "You: " + text);
      append("bot", "Agent: thinking...");
      const placeholder = log.lastChild;
      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({prompt: text})
        });
        const data = await res.json();
        placeholder.textContent = "Agent: " + (data.reply || data.error || "");
      } catch (err) {
        placeholder.textContent = "Agent error: " + err;
      }
    });
  </script>
</body>
</html>
"""

def call_llm(messages, tools=None):
    payload = {
        "model": "qwen3.5:9b",
        "messages": messages,
        "reasoning_effort": "true",
    }
    if tools:
        payload["tools"] = tools

    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TOKEN}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, context=ssl_ctx, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))

def check_disk_usage():
    proc = subprocess.Popen(["df", "-h"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, _ = proc.communicate()
    return out.decode("utf-8")

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "check_disk_usage",
            "description": "Check current root (/) disk usage on the server.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]

def run_agent(user_prompt):
    messages = [
        {"role": "system", "content": "You are a helpful system operations assistant. Answer concisely."},
        {"role": "user", "content": user_prompt},
    ]
    res = call_llm(messages, tools=TOOLS)
    msg = res["choices"][0]["message"]

    if msg.get("tool_calls"):
        messages.append(msg)
        for tool_call in msg["tool_calls"]:
            if tool_call["function"]["name"] == "check_disk_usage":
                tool_output = check_disk_usage()
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call["id"],
                    "content": tool_output,
                })
        final_res = call_llm(messages)
        return final_res["choices"][0]["message"]["content"]

    return msg.get("content", "")

class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path != "/api/chat":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length).decode("utf-8")
        try:
            data = json.loads(raw or "{}")
            prompt = (data.get("prompt") or "").strip()
            if not prompt:
                raise ValueError("Empty prompt")
            reply = run_agent(prompt)
            body = json.dumps({"reply": reply}).encode("utf-8")
            self.send_response(200)
        except Exception as exc:
            body = json.dumps({"error": str(exc)}).encode("utf-8")
            self.send_response(500)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        return

if __name__ == "__main__":
    server = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    server.serve_forever()
