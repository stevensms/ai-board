# ai-board — AI 榜单与定价

子站地址：<https://stevensms.github.io/ai-board/>（由本仓库 GitHub Pages 部署）。
内容：Arena 文本/中文/编程/视觉/智能体五榜前 20、OpenRouter 与 Azure Foundry 模型单价、
OpenRouter 实测 p50 速度与延迟、Artificial Analysis 智力榜（AA 榜）。

纯静态：页面读 `data/board.json`，无数据库、无后端；数据由 GitHub Actions 每 12 小时自动刷新、
提交并同批构建部署。页面与样式自 CC 门户（azure-control-center）的榜单页移植，渲染与交互保持一致。

## 结构

| 路径 | 作用 |
|---|---|
| `index.html`、`assets/app.js`、`assets/style.css` | 页面（表格由 JS 渲染；交互状态放 URL `?board=&sort=&q=&page=`） |
| `scripts/refresh.py` | 抓取 9 组快照写入 `data/raw/`（原子替换；单组失败只标记该组并保留旧数据） |
| `scripts/build_page.py` | 快照 → `data/board.json`（格式化、名次、区间位置、时效标记都在此步定） |
| `scripts/tests/` | 刷新与构建的不变量测试（移植自 CC `tests_django/test_ai_board.py`） |
| `.github/workflows/refresh.yml` | 定时刷新 → 提交数据 → 构建部署（UTC 05:20 / 17:20） |

## 本地运行

```bash
python3 -m unittest scripts.tests.test_refresh scripts.tests.test_build_page
python3 -m scripts.refresh      # 需要网络；AA 组需 AA_API_KEY，缺省时跳过该组
python3 -m scripts.build_page
python3 -m http.server 8000     # 访问 http://localhost:8000/ （不能以 file:// 打开，fetch 会被拦）
```

## 数据源与署名

- Arena（[lmarena.ai](https://lmarena.ai/leaderboard)，HF 数据集，CC BY 4.0，节选）
- OpenRouter（公开 models API + rankings 实测 p50；无 key）
- Azure Retail Prices API（公开；eastus2、USD、全球标准价）
- Artificial Analysis 官方免费档 API（需 `AA_API_KEY`；免费档约 100 请求/24h，每次刷新约 5-10 个请求）
- 页脚保留各来源署名（AA 条款要求，勿删）

## 维护要点

- **收录规则**（`LINES` 系列正则、Arena 前十并入逻辑）在 `refresh.py`：新命名系列加一条正则，
  不写死模型名；某组反复失败会在 `data/raw/<key>.json` 里带 `failed` 标记，页面显示「未及时更新」。
- **页面逻辑**在 `assets/app.js`（排序/搜索/分页全部客户端完成）；样式在 `assets/style.css`，
  与 CC 的 `templates/portal/leaderboards.html` 同源，改动可双向对照。
- **AA key**：仓库 Settings → Secrets and variables → Actions 里的 `AA_API_KEY`。未配置时 aa 组
  跳过、页面显示说明态，其余不受影响。
- **部署**：Pages Source = GitHub Actions。数据提交由 GITHUB_TOKEN 完成，不会触发其他工作流，
  所以刷新、提交、构建、部署必须同一 run 内完成（本工作流即如此，勿拆开）。
- **公开仓库 60 天规则**：定时工作流在仓库 60 天无提交时会被 GitHub 自动停用；本仓库每次刷新都会
  提交数据（含 fetched 时间戳，几乎必然有变化），保持活跃。若发现 Actions 里工作流被停用，
  手动 Enable 即可。
- 首次部署或改了工作流权限后，如遇 deploy 步骤报 Pages 未启用，到 Settings → Pages
  将 Source 设为 GitHub Actions。
