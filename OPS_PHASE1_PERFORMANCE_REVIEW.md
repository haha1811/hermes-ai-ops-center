# Ops Phase 1：靜態資源、圖層與 Raspberry Pi 5 效能檢查

日期：2026-05-15
範圍：`local/team_dashboard/` 前端/場景靜態資源與 read-only runtime smoke。未修改 Caddy、systemd、firewall、public exposure 或主 WebUI。

## Preflight

- 工作目錄：`/mnt/ssd/hermes/hermes-agent`
- Dashboard 目標：`local/team_dashboard/`
- Git 狀態：`tools/send_message_tool.py` 已有外部修改；`local/` 目前未追蹤。本次只新增本報告。
- Runtime：以 `TEAM_DASHBOARD_HOST=127.0.0.1 TEAM_DASHBOARD_PORT=18790 python local/team_dashboard/app.py` 做本機驗證。

## 目前資源盤點

- `index.html`：40,679 bytes，單一 HTML 內嵌 CSS/JS。
- `app.py`：27,772 bytes，read-only HTTP server + state builder。
- JSON 靜態資料：6 個 persona JSON、2 個 scene JSON，單檔約 1.2–3.7 KB。
- 無 `<img>`、`<canvas>`、外部字型、外部 CSS/JS、外部網路資源。
- `/api/state` 實測回應約 91,938 bytes，5 秒 polling 一次；目前比首頁 HTML 還大，是後續最值得優化的傳輸項。

## 圖層與視覺結構觀察

目前圖層概念清楚，但集中在單一 `index.html`：

1. 背景層：body radial/linear gradient、scanline/grid overlay。
2. 場景底層：`.scene-stage`、office/outdoor 背景、floor grid。
3. 場景 prop 層：山、雲、水、營火、辦公桌、白板、機櫃等。
4. HUD 層：mission wall、stats、panel、timeline。
5. Agent 層：`.actor`、sprite、shadow、bubble、work effect。

建議 Phase 1.1 不重做架構，只把 CSS 拆成低風險模組：

- `styles/tokens.css`：色彩、字型、spacing、z-index token。
- `styles/layout.css`：wrap/header/stats/panels/table/responsive。
- `styles/scene.css`：scene-stage、office/outdoor、props、depth/floor。
- `styles/actors.css`：actor/sprite/bubble/state。
- `styles/hud.css`：mission wall、glass panel、timeline。
- `styles/animations.css`：全部 keyframes、motion budget、reduced-motion。
- `dashboard.js`：目前 inline JS 拆出，但保持同一 read-only API 行為。

## 效能風險分析

### 已做得好的地方

- 沒有圖片與外部字型，首頁資源很輕；避免了 Raspberry Pi 5 上常見的字型/圖片 decode 成本。
- 多數動畫使用 `transform` / `opacity`，比 layout 屬性安全。
- 已有 `prefers-reduced-motion: reduce` 降級規則。
- 任務表格限制 `tasks.slice(0,18)`、timeline 限制 `events.slice(0,14)`，DOM 數量受控。
- Dashboard API 宣告 `read_only: true`，巡演模式只改前端視覺，不寫 Kanban。

### 主要風險

1. 同時運行動畫偏多：Browser 實測目前約 32–38 個 Web Animations，包含 sprite breathe/workTap、blink、holoRing、sparkle/codeBits、rackBlink、cloud/river/fire 等。
2. `filter` / `drop-shadow` / `backdrop-filter` / 大量 `box-shadow` 較多：靜態掃描顯示 `filter` 20 次、`backdrop-filter` 3 次、`box-shadow` 35 次。Pi5 Chromium 仍可跑，但長時間大螢幕展示可能造成 GPU/CPU 佔用偏高。
3. 潛在較昂貴 keyframes：`riverFlow` 動 background-position、`firePulse`/`doneGlow`/`opsBreathe` 動 filter/brightness。建議保留視覺但降低同時啟用數量或在非焦點狀態停用。
4. `/api/state` 每 5 秒傳約 92 KB，且每次 `innerHTML` 重建 team/tasks/events/mission wall。任務量變大時，網路與 DOM 更新成本會比目前動畫更值得注意。
5. 視覺檢查發現右下角色與泡泡較擁擠，這也是效能與可讀性雙重風險：泡泡若全部常駐，DOM 重繪與遮擋都會增加。

## Raspberry Pi 5 友善建議

Phase 1.1 建議（小修、低風險）：

- 加入 motion budget class，例如 `body.motion-lite`：
  - 停用或降頻 `holoRing`、`sparkle`、`codeBits`。
  - outdoor 非當前場景 props 可 `display:none` 或至少停止動畫。
  - 將 rack blink / cloud / river / fire 改為更慢週期。
- 只讓 active/running/blocked/done 狀態角色啟用強動畫；idle/ready 使用靜態或低頻 breathing。
- 將 actor bubble 改為 hover/focus 顯示或最多顯示 1–2 個 active bubble，降低遮擋與重繪。
- `/api/state` 可做前端 diff：若 task/event hash 未變，不重建表格與 timeline；team 只更新 changed actor。
- 伺服器可增加輕量 state hash/version 欄位；前端收到相同 hash 時跳過 DOM render。
- 若未來拆靜態檔，`index.html` 可繼續 `no-store`，但 versioned CSS/JS 可用 `Cache-Control: public, max-age=31536000, immutable`，避免每次重載全抓。

Phase 2 建議（需要設計/前端配合）：

- 建立 `performance` / `lite mode` UI 切換，預設 Pi5 或小螢幕使用 lite。
- 把 scene props 做 lazy enable：只啟用目前場景相關動畫，不同場景的 props 不要在 DOM 中持續動畫。
- 導入 CSS layer/z-index token，避免後續新增 hologram、世界事件時互相覆蓋。
- 對任務牆與任務表做資料摘要 API，避免完整 Kanban snapshot 長期膨脹。

## 驗證結果

- `python -m py_compile local/team_dashboard/app.py`：通過。
- inline JS 抽出後 `node --check /tmp/team_dashboard_inline_phase1_ops.js`：通過。
- 本機 runtime：`127.0.0.1:18790` 啟動成功。
- HTTP smoke：
  - `/`：200，40,679 bytes，約 19 ms。
  - `/api/health`：200，68 bytes，約 4 ms。
  - `/api/state`：200，91,938 bytes，約 21 ms，`version=0.6`，`read_only=true`。
- Browser smoke：首頁可載入，mission wall 5 lanes、actors 6、console 無 JS error。
- Browser performance probe：navigation load 約 108 ms；觀察到 32–38 個動畫。rAF sample 在工具環境約 11.9 FPS，可能受遠端/無頭瀏覽器限制，不直接等同 Pi5 真實 FPS，但足以標記「動畫數量需控管」。

## 結論

Phase 1 可運作且目前首頁重量合理，未見阻塞上線的效能問題；但在 Raspberry Pi 5 長時間展示情境，主要技術債是「動畫數量 + filter/backdrop/shadow + 5 秒全量 DOM 重建」。建議下一階段先做 motion-lite、bubble 限量顯示、前端 render diff，再進一步拆 CSS/JS 與 state hash。