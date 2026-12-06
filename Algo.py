import threading
from flask import Flask
import os
import nifty_bot

app = Flask(__name__)

# बैकग्राउंड में Nifty 50 बॉट चालू करना
threading.Thread(target=nifty_bot.run_nifty_bot, daemon=True).start()

@app.route("/")
def home():
    if os.path.exists("nifty_hisab.txt"):
        with open("nifty_hisab.txt", "r", encoding="utf-8") as f:
            logs = f.read()
        return f"<pre style='background:#111;color:#0f0;padding:15px;font-size:14px;'>{logs}</pre>"
    return "<h3>🟢 Nifty 50 Paper Trading Bot चालू हो रहा है... (30 सेकंड बाद रिफ्रेश करें)</h3>"

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=7860)
