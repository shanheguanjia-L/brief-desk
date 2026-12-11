# 安全問題回報 / Reporting a vulnerability

**請不要在公開的 Issue 貼出安全漏洞。** / **Please do not open a public issue for security problems.**

請用 GitHub 的私下回報：這個倉庫頁面 → **Security** → **Report a vulnerability**。
Use GitHub private vulnerability reporting: **Security** tab → **Report a vulnerability**.

- 這是個人維護的專案，我們會盡力在 14 天內回覆，但不保證修復時間。
  This is a personally maintained project. We aim to reply within 14 days but cannot promise a fix timeline.
- 特別在意的問題 / We especially care about:
  - 繞過 Telegram 只接本人私訊的限制 / bypassing the Telegram owner-only, private-chat-only check
  - 讓 `.briefignore` 或金鑰檢查失效，使筆記被送出 / getting ignored notes or secrets sent to an AI provider
  - 繞過花費上限、合併前的人工確認、或「驗收後改檔就失效」/ bypassing the budget cap, the human merge gate, or evidence invalidation
  - 從本機以外的地方操作網頁入口 / reaching the web UI from outside localhost

已知且寫在 README 的限制（例如 AI 可以透過你允許的測試指令執行程式）不算漏洞，但歡迎提出更好的防法。
Limitations already documented in the README (e.g. the agent can run code through your allowed test commands) are not vulnerabilities, but better mitigations are welcome.
