[English](OPENBAR-BARS.md) · [简体中文](OPENBAR-BARS.zh-CN.md)

# OpenBar 行情精简与客观指标工具（`tools/openbar_bars.py`）

> **定位与边界**：可选、无状态、严格只读的配套 CLI，**仅在按需读取精确行情数值时使用**。
> - **视觉优先**：日常看盘请直接使用 [`tools/window_capture/cli.py`](WINDOW-CAPTURE.zh-CN.md) 截图；除非需要精确数字、客观比例、批量核验或统计，否则**不要**调用本工具。
> - **完全解耦**：不依赖 `tools/window_capture/`、`lindy_assistant/` 核心或 OpenBar MCP。
> - **零 pip 依赖 / 零常驻 / 零跨会话缓存**：纯 Python 3.10+ 标准库，执行完立即退出。

---

## 1. 安全与历史回放防泄露规则

1. **仅允许本机回环地址**：仅接受 `http://127.0.0.1`、`localhost` 或 `::1`（通过 `--base-url` 或环境变量 `OPENBAR_API_BASE` 配置，默认 `http://127.0.0.1:19836`）。拒绝非本机地址与内嵌账密 URL。
2. **只读接口白名单**：仅调用 `replay_state`、`chart_state`、`chart_list`、`chart_bars`、`history_bars`。禁止任何写入、下单、账户、资金或警报接口，绝不切换用户图表窗格。
3. **凭据隔离**：可选 `Bearer` 令牌仅从环境变量 `OPENBAR_API_KEY` 读取，绝不打印或写入错误信息。
4. **回放防泄露（fail-closed）**：
   - 每次读取数据前**强制先查 `replay_state`**；服务不可达或返回异常时立即拒绝。
   - 回放激活（`active: true`）时：
     - 必须具备合法整数截断时间 `until`（否则返回 `replay_anchor_unavailable`）。
     - 绝不读取 `chart_state.lastPrice`（OpenBar 文档已明确其可能返回实时价）。
     - 激活图走 `chart_bars`，并二次核验所有返回 K 线开盘时间不超过 `until`。
     - 非激活窗格 / 指定 `--symbol`+`--interval` / `--all-panes` 调用 `history_bars` 时强制传 `end <= until`，并**严格剔除任何时间跨度覆盖 `until` 之后的未完成 K 线**（如回放停在 `10:15` 时剔除 `10:00–10:30` 的 30 分钟 K 线），防止未来高低收与成交量泄露。
   - 批量读取（`--all-panes`）前后**各核验一次 `replay_state`**；中途若品种、周期、标签页或回放锚点变化，返回 `context_changed_during_batch`，绝不静默混合不同时间点的数据。

---

## 2. 常用命令

```powershell
# 激活图表无损精简 CSV（默认 limit=20）
python "<REPO_ROOT>/tools/openbar_bars.py" --mode csv --limit 20

# 客观 K 线形态与量比摘要（不含交易信号、趋势分类或近似 EMA）
python "<REPO_ROOT>/tools/openbar_bars.py" --mode summary --rvol-window 20

# 指定品种周期或多周期批量读取（不切换 UI 窗格）
python "<REPO_ROOT>/tools/openbar_bars.py" --symbol BTCUSDT --interval 5m --limit 10 --mode csv
python "<REPO_ROOT>/tools/openbar_bars.py" --all-panes --limit 5 --mode csv

# 明确历史时间范围（Unix ms 或带时区 ISO 8601）
python "<REPO_ROOT>/tools/openbar_bars.py" --symbol BTCUSDT --interval 30m --start 2027-01-01T00:00:00+08:00 --limit 50 --mode csv

# 机器可读 JSON
python "<REPO_ROOT>/tools/openbar_bars.py" --mode json --limit 10
```

---

## 3. 数据与客观计算口径

- **无损精度**：保留原始 `O,H,L,C,V` 有效小数位，绝不强行四舍五入到两位小数。
- **清晰溯源**：头部标明 `symbol`、`interval`、`src`、`tz`、`n`、`truncated`、`replay`、`last_state` 及可选 `replay_until`。不将“最近 N 根”冒充“屏幕实际可见 N 根”。
- **不硬编码 140 根上限**：公共默认 `--limit` 为 `20`（合法范围 `1..5000`）；个人默认参考上限应写在仓库外 `<DATA_ROOT>/USER_TOOLS.md`。
- **仅客观数学计算（`--mode summary`）**：`range`（全幅）、`body`（实体）、`upper_wick`（上影）、`lower_wick`（下影）、`body_pct`（实体占比）、`close_pos_pct`（收盘在高低区间位置）、`window_high`、`window_low`、`avg_vol_closed` 以及相对前 `N` 根**已收盘** K 线的 `rvol`。
  - 零振幅时 `body_pct` / `close_pos_pct` 返回 `null`。
  - 零成交量或样本不足时如实返回 `null` 与 `rvol_sample_n`。
  - 最新 K 线未收盘或收盘状态不明时返回 `rvol: null` 与 `rvol_comparable: false`（禁止把未完成量直接当缩量/放量）。
  - `elapsed_pct` **仅**对连续 24/7 加密交易对与固定时长周期计算；中国期货（`DCE:`、`SHFE:`、`CZCE:`、`INE:`、`CFFEX:` 等含午休/夜盘/节假日市场）、股票及不定长周期统一返回 `null`（`elapsed_basis: "unknown_session_schedule"`），绝不伪造进度。

---

## 4. 失败与降级行为

OpenBar 未启动、本地 API 未开启、请求超时或返回畸形数据时，CLI 返回非零退出码及结构化错误（`openbar_unreachable`、`openbar_http_error`、`malformed_response`、`replay_anchor_unavailable`、`context_changed_during_batch`、`non_loopback_forbidden`），绝不自动开启服务、修改配置或静默回退为实时数据。
