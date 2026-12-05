"""极简 Alertmanager webhook sink：把告警 JSON 追加到共享日志。

仅用于本机告警链路验证/审计，不是 IM/邮件通知。
"""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

LOG_PATH = os.getenv("ALERT_LOG", "/app/var/logs/alerts.log")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(body)
            line = json.dumps(
                {"kind": "alertmanager", "payload": payload}, ensure_ascii=False,
            )
        except Exception:
            line = json.dumps({"kind": "alertmanager_raw", "body": body}, ensure_ascii=False)
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
