# 技能 MCP（分享技能給外部 Agent，2026-12-11）

把自己挑的技能，透過既有的研究 MCP（`https://tymultiverse.cc/maya-sawa/market/research/mcp`）給 claude.ai、ChatGPT、Codex、Claude Code 等支援遠端 MCP 的 Agent 讀。沒有新增服務或 Keycloak audience。

| 工具 | 參數 | 回傳 |
|---|---|---|
| `list_skills` | 無 | 已分享技能的 name、description、附帶檔案清單 |
| `get_skill` | `name`，選填 `file` | SKILL.md 全文；帶 `file` 時回該附帶檔案 |

## 權限
- 同一個端點、同一個 token（`research.read` scope、研究端點 audience）。
- token 帶有 `ty-research-mcp` client 角色 `skills-reader`（`SKILLS_MCP_ROLE`）才會在 `tools/list` 看到、也才能呼叫這兩個工具；只有 `research-reader` 的人看不到。
- 角色在 Keycloak PeopleSystem → Clients → ty-research-mcp → Roles，指派給擁有者帳號。

## 哪些技能會分享
- 只有 SKILL.md front matter 寫 `share: mcp` 的技能。預設不分享。
- 私有技能 repo（ty-multiverse-skills）不進 maya-sawa（公開 repo），也不進映像；內容存在資料表 `maya_sawa_shared_skill`。
- 發布腳本 `publish-mcp-skills.py`（技能 repo 根目錄）遇到像金鑰／token 的字串就停止。
- 牽涉跳板機、備用碼、Keycloak 救援、券商 API、成人內容、個人求職的技能不要標 `share: mcp`。

```mermaid
flowchart LR
  S[技能 repo：SKILL.md 有 share: mcp] --> P[publish-mcp-skills.py：挑選＋擋秘密]
  P -->|oke tunnel + kubectl exec| I[import_shared_skills：整批取代]
  I --> T[(maya_sawa_shared_skill)]
  A[外部 Agent] -->|Keycloak OAuth| M[研究 MCP]
  M --> R{token 有 skills-reader?}
  R -- 否 --> X[只有研究工具]
  R -- 是 --> K[list_skills / get_skill] --> T
```

## 發布
```powershell
cd F:\002-workspace\ty-multiverse\skills
python publish-mcp-skills.py | ssh oke-node-tunnel "kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.scripts.import_shared_skills"
```
每次發布會讓資料表剛好等於目前標了 `share: mcp` 的技能；拿掉標記再發布一次即可撤回。

## 開發方法
1. 先寫 `tests/test_skills_mcp.py`：一般研究讀者看不到也叫不到技能工具；有 `skills-reader` 的才看得到；讀 SKILL.md、讀附帶檔、查無、非法名稱；資料表整批取代會刪掉撤回的技能。
2. `research_user` 回傳 claims，路由依角色選擇只有研究工具或研究＋技能工具的 `McpServer`，不改 `mcp_core`。
3. `get_skill` 輸出上限 120,000 bytes，比研究工具大；附帶檔用 `file` 逐一讀。

## 測試
```powershell
poetry run python -m pytest tests/test_skills_mcp.py tests/test_research_mcp.py tests/test_research_mcp_tools.py tests/test_mcp_core.py -q
```
