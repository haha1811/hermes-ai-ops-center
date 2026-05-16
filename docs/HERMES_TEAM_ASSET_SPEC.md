# Hermes Team 美術資產需求規格

版本：v0.1
適用範圍：`local/team_dashboard` 小哈團隊辦公室動態畫面
目標：讓 Gemini / ChatGPT / image model 產生的圖片、GIF、PNG、SVG，可以直接丟進 `assets/` 後被 Hermes Team Dashboard 自動偵測並套用。

---

## 1. 目前 UI 缺少的美術素材盤點

目前畫面多數元素是 CSS / emoji / 文字生成，缺少可替換的正式美術資產：

1. 場景背景
   - 辦公室主背景仍以 CSS 漸層、桌子、白板、機櫃組合呈現。
   - 戶外場景仍以 CSS 山、雲、河流、營火呈現。
   - 缺少高一致性的 16:9 背景圖與前景道具圖層。

2. Agent 角色
   - 成員目前以 emoji + CSS 方塊 sprite 表現。
   - 缺少每位角色的 idle / ready / working / meeting / blocked / celebrating / offline 狀態圖。
   - 缺少透明背景角色 PNG / GIF / SVG。

3. 狀態特效
   - working / blocked / celebrating 等狀態目前主要靠 CSS 動畫。
   - 缺少可套用在角色旁邊的工具火花、問號、完成星星、掃描線等特效圖。

4. UI 裝飾
   - 任務牆、HUD、狀態 pill、面板邊框目前都是 CSS。
   - 缺少可替換的 UI 框、徽章、按鈕、分隔線、狀態 icon。

5. Hologram / 指揮中心元素
   - capacity hologram 目前是 CSS 橢圓與條紋。
   - 缺少全息投影底座、容量環、掃描網格、任務雷達等透明 PNG / SVG / GIF。

---

## 2. assets 資料夾結構

固定根目錄：

```text
local/team_dashboard/assets/
├── scenes/      # 場景背景、前景、道具
├── agents/      # 小哈團隊角色圖、狀態圖、動畫 GIF
├── effects/     # 狀態特效、粒子、問號、星星、工具火花
├── ui/          # HUD、面板、按鈕、任務卡、badge、icon
└── hologram/    # 全息投影、容量環、掃描網格、雷達圖層
```

支援格式：

- 靜態：`.png`, `.svg`, `.webp`, `.jpg`, `.jpeg`
- 動畫：`.gif`, `.webp`, `.svg` animation
- 建議優先順序：透明 PNG / SVG > animated GIF / WebP > JPG

---

## 3. 素材命名規範

全部使用小寫英數、hyphen，不使用空白與中文檔名。

基本格式：

```text
{category}-{target}-{variant}-{state}@{scale}.{ext}
```

若不需要 scale 可省略：

```text
agent-coder-working.png
scene-office-background.webp
hologram-capacity-ring.gif
```

### category 固定值

- `scene`
- `agent`
- `effect`
- `ui`
- `hologram`

### Agent role 固定值

- `main_hermes`
- `orchestrator`
- `researcher`
- `coder`
- `reviewer`
- `ops`

檔名中可用底線或 hyphen，asset loader 會正規化：

```text
agent-main_hermes-idle.png
agent-main-hermes-idle.png
```

### 狀態 state 固定值

- `idle`
- `ready`
- `working`
- `meeting`
- `blocked`
- `celebrating`
- `offline`

---

## 4. 必要素材清單

### A. scenes/

| 檔名建議 | 用途 | 尺寸 | 比例 | 透明背景 | 建議風格 | 需要動畫 |
|---|---|---:|---:|---|---|---|
| `scene-office-background.webp` | 辦公室主背景 | 1920x1080 | 16:9 | 否 | anime AI ops center、暖色玻璃 HUD、可愛辦公室 | 否 |
| `scene-office-foreground.png` | 辦公室前景光影/桌緣/地板道具 | 1920x1080 | 16:9 | 是 | 半透明、不要遮住角色 | 否 |
| `scene-office-props.svg` | 白板、桌子、機櫃、沙發等可縮放道具 | 1920x1080 | 16:9 | 是 | 扁平向量、霓虹邊線 | 否 |
| `scene-outdoor-background.webp` | 戶外高山流水營地主背景 | 1920x1080 | 16:9 | 否 | 可愛像素/動畫風、藍天、山、河流 | 否 |
| `scene-outdoor-foreground.png` | 戶外前景草叢、營火、石頭 | 1920x1080 | 16:9 | 是 | 明亮、不要過度複雜 | 可選 |
| `scene-outdoor-clouds.gif` | 天空雲朵或風動效果 | 1920x1080 | 16:9 | 是 | 慢速、低對比 | 是 |

### B. agents/

每位 Agent 至少提供 idle 與 working；完整版提供 7 狀態。

角色：`main_hermes`, `orchestrator`, `researcher`, `coder`, `reviewer`, `ops`

| 檔名建議 | 用途 | 尺寸 | 比例 | 透明背景 | 建議風格 | 需要動畫 |
|---|---|---:|---:|---|---|---|
| `agent-main_hermes-idle.png` | 小哈待命 | 512x512 | 1:1 | 是 | 小狐狸 AI 管家、胸口 H 徽章 | 否 |
| `agent-main_hermes-working.gif` | 小哈工作中 | 512x512 | 1:1 | 是 | 開終端/全息板、Wi-Fi 耳閃光 | 是 |
| `agent-orchestrator-ready.png` | Orchestrator 待派工 | 512x512 | 1:1 | 是 | 任務指揮官、Kanban 卡片 | 否 |
| `agent-orchestrator-meeting.gif` | Orchestrator 會議同步 | 512x512 | 1:1 | 是 | 指揮棒、卡片浮動 | 是 |
| `agent-researcher-working.gif` | Researcher 資料採集 | 512x512 | 1:1 | 是 | 菇菇偵察員、放大鏡掃描 | 是 |
| `agent-coder-working.gif` | Coder 建置中 | 512x512 | 1:1 | 是 | 豆芽工匠、鍵盤、扳手火花 | 是 |
| `agent-reviewer-working.gif` | Reviewer 審查中 | 512x512 | 1:1 | 是 | 放大鏡、checklist、綠色勾勾 | 是 |
| `agent-ops-working.gif` | Ops 巡邏中 | 512x512 | 1:1 | 是 | 黑貓工程師、機櫃燈號、封包 | 是 |
| `agent-{role}-blocked.png` | 卡關狀態 | 512x512 | 1:1 | 是 | 問號、橘紅警示、白板旁 | 否 |
| `agent-{role}-celebrating.gif` | 完成狀態 | 512x512 | 1:1 | 是 | 星星、綠光、跳一下 | 是 |
| `agent-{role}-offline.png` | 離線/睡眠 | 512x512 | 1:1 | 是 | 半透明或睡眠 Zzz | 否 |

圖片安全框：角色主體請放在中央 70%，四周保留透明邊界，避免被 bubble / 名牌壓住。

### C. effects/

| 檔名建議 | 用途 | 尺寸 | 比例 | 透明背景 | 建議風格 | 需要動畫 |
|---|---|---:|---:|---|---|---|
| `effect-working-sparks.gif` | 工作時工具火花 | 256x256 | 1:1 | 是 | 黃/青色像素火花 | 是 |
| `effect-blocked-question.gif` | 卡關問號 | 256x256 | 1:1 | 是 | 橘紅問號、微抖動 | 是 |
| `effect-celebrating-stars.gif` | 完成星星 | 256x256 | 1:1 | 是 | 綠/金星星爆開 | 是 |
| `effect-ready-dots.gif` | 等待派工點點 | 256x256 | 1:1 | 是 | 柔和呼吸點點 | 是 |
| `effect-meeting-sync.gif` | 會議同步波紋 | 512x256 | 2:1 | 是 | 全息線條、卡片交換 | 是 |
| `effect-offline-zzz.png` | 離線睡眠 | 256x256 | 1:1 | 是 | 半透明 Zzz | 否 |

### D. ui/

| 檔名建議 | 用途 | 尺寸 | 比例 | 透明背景 | 建議風格 | 需要動畫 |
|---|---|---:|---:|---|---|---|
| `ui-logo-hermes-team.svg` | 頁首/品牌標誌 | 512x160 | 3.2:1 | 是 | 小哈團隊、H 徽章、霓虹可愛 | 否 |
| `ui-panel-frame.svg` | 面板框線 | 512x512 | 1:1 | 是 | glassmorphism + pixel corners | 否 |
| `ui-task-card.svg` | 任務卡片背景 | 480x220 | 約 2.2:1 | 是 | Kanban card、柔和陰影 | 否 |
| `ui-status-pill.svg` | 狀態 pill 裝飾 | 320x96 | 約 3.3:1 | 是 | 圓角、可讀性優先 | 否 |
| `ui-icon-gateway.svg` | Gateway 狀態 icon | 128x128 | 1:1 | 是 | 訊號塔/封包 | 否 |
| `ui-icon-readonly.svg` | Read-only 模式 icon | 128x128 | 1:1 | 是 | 盾牌/眼睛 | 否 |

### E. hologram/

| 檔名建議 | 用途 | 尺寸 | 比例 | 透明背景 | 建議風格 | 需要動畫 |
|---|---|---:|---:|---|---|---|
| `hologram-capacity-ring.gif` | Capacity 環形投影 | 768x384 | 2:1 | 是 | 青藍全息、低透明、循環自然 | 是 |
| `hologram-capacity-dome.png` | 中央全息罩 | 1024x512 | 2:1 | 是 | 橢圓投影、不要遮角色 | 否 |
| `hologram-scan-grid.gif` | 掃描網格 | 1024x512 | 2:1 | 是 | 細線、低亮度、慢速掃描 | 是 |
| `hologram-task-radar.gif` | 任務雷達 | 512x512 | 1:1 | 是 | 雷達圈、節點、柔和閃爍 | 是 |

---

## 5. 外部 AI 生成提示詞建議

通用風格提示：

```text
cute anime AI operations center, cozy Taiwanese office, Hermes Team, glassmorphism HUD, soft neon cyan and warm gold, pixel-idle-game friendly characters, transparent background when requested, clean silhouette, no text, no watermark, no logo unless specified
```

角色透明 PNG/GIF 提示：

```text
single chibi character sprite, centered, transparent background, 512x512, clean silhouette, soft neon rim light, no text, no watermark, readable at small size, Hermes Team {role} {state}, cute but professional AI teammate
```

場景背景提示：

```text
16:9 background, cozy anime AI team office, hologram command table, kanban whiteboard, server rack, warm desk lights, soft neon cyan HUD, no characters, no text, no watermark, leave open floor space for six character sprites
```

---

## 6. 可替換式 Asset Loader 規格

Builder Agent 已建立 asset loader 的設計目標：

1. 啟動時掃描 `assets/scenes`, `assets/agents`, `assets/effects`, `assets/ui`, `assets/hologram`。
2. `/api/assets` 回傳可公開的 asset catalog，不回傳本機絕對路徑。
3. 前端 `asset-loader.js` 讀取 catalog。
4. 若找到對應檔名，優先套用外部圖片；找不到時保留現有 CSS / emoji fallback。
5. 使用者未來只要把圖丟進 `assets/`，下一次 browser refresh 或 5 秒輪詢後即可套用。
6. loader 不寫 Kanban、不改 Hermes 狀態，只處理 presentation layer。

套用優先序：

1. `agent-{role}-{state}.{ext}`
2. `agent-{role}-idle.{ext}`
3. 既有 emoji/CSS sprite fallback

場景優先序：

1. `scene-{scene_id}-background.{ext}`
2. `scene-{scene_id}-foreground.{ext}`
3. 既有 CSS 場景 fallback

Hologram 優先序：

1. `hologram-capacity-ring.{ext}`
2. `hologram-capacity-dome.{ext}`
3. 既有 CSS hologram fallback

---

## 7. 驗收標準

- `assets/scenes`, `assets/agents`, `assets/effects`, `assets/ui`, `assets/hologram` 存在。
- `/api/assets` 可列出上述分類中的圖片/GIF/SVG，不暴露本機絕對路徑。
- 沒有素材時，原 UI 不壞，仍使用 CSS/emoji fallback。
- 放入 `assets/agents/agent-coder-working.png` 後，coder working 狀態會自動改用圖片。
- 放入 `assets/scenes/scene-office-background.webp` 後，office 場景會自動套用背景圖。
- 放入 `assets/hologram/hologram-capacity-ring.gif` 後，capacity hologram 會自動使用該動畫。

---

## 8. 給班長的最小交付清單

如果先請外部 AI 產圖，建議第一批只做 10 張：

1. `scene-office-background.webp`
2. `scene-outdoor-background.webp`
3. `agent-main_hermes-idle.png`
4. `agent-orchestrator-working.gif`
5. `agent-researcher-working.gif`
6. `agent-coder-working.gif`
7. `agent-reviewer-working.gif`
8. `agent-ops-working.gif`
9. `effect-celebrating-stars.gif`
10. `hologram-capacity-ring.gif`

這 10 張就能讓 Hermes Team 從 CSS/emoji 原型，開始變成真正可擴充的「小哈團隊世界」。
