# MoviePilot 插件仓库（个人维护版）

个人自用的 [MoviePilot](https://github.com/jxxghp/MoviePilot) 插件仓库，收录 4 个插件：**群聊区**、**农场自动化**、**PT自动任务助手**、**包子幸运大转盘**。

可直接作为 MoviePilot 的**自定义插件仓库**使用。

---

## 插件一览

| 插件 | 名称 | 版本 | 代码目录 | 登记于 | 作者 |
|---|---|---|---|---|---|
| GroupChatZone | 群聊区 | 2.3.4 | `plugins/groupchatzone/` | 根 `package.json` | yyzhou94, KoWming, madrays |
| FarmAuto | 农场自动化 | 1.7 | `plugins.v2/farmauto/` | `package.v2.json` | bfjy, yyzhou94 |
| PTAutoTasker | PT自动任务助手 | 1.5.1 (V2) / 3.0.0 (V3) | `plugins.v2/ptautotasker/`、`plugins.v3/ptautotasker/` | `package.v2.json`、`package.v3.json` | tmzg0000, yyzhou94 |
| BaoziLottery | 包子幸运大转盘 | 3.0.14 | `plugins.v3/baozilottery/` | `package.v3.json` | JinxJie, yyzhou94 |

> ✅ **PTAutoTasker 同时提供 V2 与 V3 原生版本**：MoviePilot 2.x 用 `plugins.v2/ptautotasker/`（v1.5.1，`system_version >=2.0.0,<3.0.0`）；MoviePilot 3.x 用 `plugins.v3/ptautotasker/`（v3.0.0，`system_version >=3.0.0`）。两版业务逻辑一致，仅导入层适配不同。
>
> ⚠️ **BaoziLottery 是 V3 原生插件**，需要 MoviePilot `system_version >= 3.0.0`，依赖 `curl_cffi>=0.7.0`。

---

## 在 MoviePilot 中启用

### 方式 A：自定义插件仓库（推荐）
1. MoviePilot → **设置 → 插件 → 插件仓库**，填入：
   ```
   https://github.com/yyzhou94/MoviePilot-Plugins
   ```
2. 回到 **插件** 页面，点右上角 **刷新/更新插件库**（这一步不能省，否则拉不到新代码）
3. 找到目标插件，点 **安装/更新**

### 方式 B：手动放置
把插件目录（如 `plugins.v2/ptautotasker/`）整个复制到 MoviePilot 的插件目录，重启 MoviePilot。

---

## 各插件说明

### 1. 群聊区（GroupChatZone）v2.3.4
执行站点**喊话**、获取反馈、定时任务，支持 FlareSolverr 绕过 Cloudflare。

**相对上游改动**：`plugins/groupchatzone/__init__.py` 的 `target_site_names` 白名单追加 **「库非」**（`kufei.org`，标准 NexusPHP 站，通用 `NexusPHPHandler` 即可处理，无需新增 handler）。

**配置库非喊话**：
1. 站点管理添加库非（`https://kufei.org/index.php`，带有效 Cookie）
2. 插件配置：`选择站点` 勾选 **库非**；`自定义消息` 填一行：
   ```
   库非|库非福利求上传
   ```
   多条/自定义间隔：`库非|库非福利求上传|第二条|60s`
3. 点【立即运行一次】测试

> ⚠️ 站点名三处必须一致：站点管理里的名字 = 白名单里的名字 = 自定义消息行首的名字。

---

### 2. 农场自动化（FarmAuto）v1.7
适配多个站点的魔法农场，支持自动收获与智能交易。

**支持站点**：PlayLet、NovaHD、好学、包子、HDClone、**拾刻(PTSKit)**

**相对上游改动**：
- 新增 **拾刻（PTSKit，`www.ptskit.org`）**：农场页 `magic_farm.php`，货币=魔力，农作物 20% 概率双倍收获
- 新增 **HDClone（`pt.hdclone.top`）**：定制版 `magic_farm.php`，作物/动物与默认不同，已按其 16 项（8 作物 + 8 动物）单独适配
- 网络层优化（见下方「网络与超时」章节）
- **v1.7 修复「收获/种植/养殖失败」误报**：
  - 动作 URL 改为直接复用页面上带 `hash`/token 的真实链接，不再用模板拼（模板拼出来的链接会被站点拒绝）
  - 结果判定改为「地块状态优先」：收获后地块变空地、补种后地块变生长中即算成功，不再靠整页关键词猜
  - 失败关键词不再整页匹配（旧版页面别处出现「失败」「错误」就会把真成功的操作判成失败）
  - 成熟作物不再因「市价 ≤ 成本」而烂在地里（照样收获，仅在盈利时出售）
  - 自动收获模式只对真空地补种；新增余额识别，余额不足直接跳过并说明原因

> 注意：HDClone 与拾刻的**出售 key 格式**按 `crop_1`/`animal_N` 兜底假设，若出售失败请反馈对应仓库页 HTML。

---

### 3. PT自动任务助手（PTAutoTasker）v1.5.1 / v3.0.0
PT 站点**任务领取 / 福利兑换 / 游戏 / 自动刮奖**助手，支持 18 个站点共 23 个任务。

| 站点 | 任务 |
|---|---|
| 藏宝阁 / 蟹黄堡 / 财神 / Ptskit | 任务领取 |
| 13City | 每日做种、每月做种 |
| 自由农场 | 每周任务领取 |
| HDVIDEO | 自动刮奖 |
| 垃圾堆 / LongPT / NovaHD | 每月任务 / 每月保种 |
| 柠檬 | 每日神游 |
| LuckPT | 勋章奖励（每日幸运星 +1000） |
| 青蛙 | 每日 1k 蝌蚪 |
| 躺平 | 任务领取、每日 1000 次抽奖、每日 2 次老虎机 |
| 象站 | 打 Boss |
| 织梦 | 勋章奖励 |
| CARPT / Vc-Lib | 任务领取 / 每周上传 + 每周魔力值 |

**相对上游改动（1.2.9 ~ 3.0.0）**：
- **网络与超时优化**（详见下方章节）：Session 连接池、分阶段超时（10s/30s）、瞬时故障重试 2 次；躺平抽奖批量由 100 降为 25。
- **非 JSON 响应诊断**：`.json()` 失败时附带 HTTP 状态码、Content-Type 与响应片段，不再只报 `Expecting value: line 1 column 1 (char 0)`，便于区分 Cookie 失效跳转登录页 / 限流 / 网关错误。
- **POST 防重复扣票**：读超时/5xx 仅对幂等 GET 重试；POST/PUT/DELETE 只在连接尚未建立（`ConnectTimeout`）时重试，避免刮奖、抽奖、领奖请求重发。
- **状态判定修正**：自由农场「认领人数已达上限」正确判为失败（与 CARPT 对齐）。
- **V3 原生支持**：新增 `plugins.v3/ptautotasker/`（v3.0.0），导入层兼容 MoviePilot V3 的 `app.sdk.*` / `app.db.oper.site` 并保留旧路径回退。

---

### 4. 包子幸运大转盘（BaoziLottery）v3.0.14
基于 [JinxJie/MoviePilot-Plugins](https://github.com/JinxJie/MoviePilot-Plugins) 的 V3 版本移植，支持单抽/官方十连、魔力护栏、奖品统计、结果通知、中奖站内信清理，以及默认关闭的临时邀请自动回收。

**相对上游改动**：① 改为固定抽奖间隔（对齐油猴脚本）；② 修复「临时邀请回收库存复核未通过（预期剩余 0 个，最后观测数量 1 个；只读复核 3 次）」误报；③ 回收失败不再暂停本轮（对齐油猴脚本）。

**失败继续回收**：任何一次回收未完成（复核未通过 / 网络异常 / 读取失败）都只记录状态，**不会关闭后续触发**。下一次抽奖确认或下一轮运行时会重新读取库存，把之前漏掉的临时邀请继续回收；中断前已核验成功的数量照常累计，未知结果不重复提交。日志从「回收已暂停…本轮不再发送回收请求」改为「本轮自动回收未完成…后续触发将继续尝试」。

**固定间隔**：配置里的「⏱ 固定抽奖间隔（秒）」是全局恒定值，不随上一抽响应时长变化；站点临时拒绝（重复点击/频繁/太快/冷却）时不计抽奖次数和魔力，按该间隔重试；站点通过 `Retry-After` 明确要求更长等待时才服从，超过 300 秒则停止本轮。

- 上游只认「库存数量必须减 1」；站点偶发库存文本滞后时，回收其实已到账（+25,000 魔力），却被判失败并停止本轮。
- 本版本沿用油猴脚本的多信号判定：**库存数减少 / 魔力到账（≥25,000×0.9）/ 回收表单消失 / 站点成功提示**，任一命中即确认本次回收，之后按“预期剩余数”推进，不再重复提交。
- 只放宽「回收后的只读复核」；初始库存读取、表单提交地址与登录态校验不变，没有正向信号时仍按原逻辑失败。
- 日志出现 `包子临时邀请回收经多信号确认：魔力到账 +25,000（预期剩余=0，观测=1）` 属正常：已到账但站点库存文本未刷新。

**配置**：填入包子站完整 Cookie；开启抽奖前/确认后的自动回收前，建议先小次数验证。

**测试**：`python -m pytest tests/v3/baozilottery/test_native.py -q`，当前 **417 passed**（mock 会话，不访问站点）。

---

## 网络与超时（重点排查区）

三个插件都在**跨境/高延迟线路**下运行（实测部分 PT 站首包可达 15 秒）。本仓库统一做了以下优化：

### 已做的优化
| 优化 | 作用 |
|---|---|
| **连接复用** | 全局 `Session` + `HTTPAdapter` 连接池，同一站点多次请求只握手一次，省掉高延迟下每请求的 TCP+TLS 往返 |
| **分阶段超时** | 拆成「连接超时」与「读取超时」，连接慢快速失败，不白等读取预算 |
| **自动重试** | 瞬时故障（读取超时 / 连接重置 / DNS 临时失败 / 5xx）自动重试 2 次，退避递增；**4xx 不重试** |
| **友好错误提示** | 日志区分「连接超时 / 读取超时 / DNS 解析失败 / 连接被拒 / SSL 失败」，不再只丢一串原始堆栈 |

### 当前超时配置
| 插件 | 范围 | 连接 | 读取 |
|---|---|---|---|
| **PTAutoTasker** | 全局默认（17 站） | 10s | 30s |
| | 躺平抽奖（每批 25 次） | 10s | 60s |
| | 躺平老虎机 / Vc-Lib | 10s | 30s |
| **FarmAuto** | 全部农场请求 | 10s | 30s |
| **GroupChatZone** | 通用 NexusPHP | **3.05s** | 10s |

> ⚠️ **GroupChatZone 的连接超时 3.05 秒是全仓最短短板**。PT 站普遍套 Cloudflare，从国内握手超 3 秒就失败。若群聊区频繁超时，建议改`sites/__init__.py` 里的 `timeout=(3.05, 10)` 为 `(10, 30)`。

### 常见报错对照
| 日志关键字 | 含义 | 建议 |
|---|---|---|
| `Read timed out` | 连上了但服务器迟迟不返回数据 | 线路慢，加长读取超时或降低单批数量 |
| `ConnectTimeout` | TCP/TLS 握手都没完成 | 出口线路问题，可尝试走代理 |
| `Temporary failure in name resolution` | DNS 临时故障 | 已内置重试；仍失败则该域名可能已失效 |
| `认领人数已达上限` / `有其他进行中的任务` | 站点侧限制 | **正常**，非故障 |
| `Expecting value: line 1 column 1` | 站点返回非 JSON（多为登录页 HTML / 限流 / 网关错误） | v1.5.1 / v3.0.0 起会附带状态码与响应片段；优先检查对应站点 Cookie |

### 进一步优化（宿主网络层面，需自行操作）
1. **启用 BBR** —— 高延迟国际链路提速最明显。CentOS 7 需先装 `elrepo` 的 `kernel-lt` 并重启
2. **DNS 调优** —— 对比不同 DNS 解析出的 IP，挑选首包最低的
3. **代理线路** —— PT 站走代理要权衡延迟与 **IP 干净度**（PT 站普遍 ban 机房 IP）

---

## 目录结构

```
MoviePilot-Plugins/
├── package.json                      # v1 插件清单（GroupChatZone）
├── package.v2.json                   # v2 插件清单（FarmAuto、PTAutoTasker 1.5.1）
├── package.v3.json                   # v3 插件清单（PTAutoTasker 3.0.0、BaoziLottery）
├── plugins/
│   └── groupchatzone/                # 群聊区
├── plugins.v2/
│   ├── farmauto/                     # 农场自动化
│   │   └── net_util.py               # 网络层封装（连接池/超时/重试/错误提示）
│   └── ptautotasker/                 # PT自动任务助手（V2，v1.5.1）
│       └── utils/
│           ├── config.py             # 超时/重试配置
│           └── custom_requests.py    # 网络层封装（连接池/超时/重试/JSON诊断）
└── plugins.v3/
    ├── ptautotasker/                 # PT自动任务助手（V3 原生，v3.0.0）
    │   ├── __init__.py               # V3 兼容导入
    │   ├── base/ sites/ utils/       # 业务与网络层（与 V2 同步）
    └── baozilottery/                 # 包子幸运大转盘（回收复核已修复）
        ├── __init__.py
        └── pyproject.toml
```

---

## 更新日志摘要

### FarmAuto
- **v1.5** 修复智能交易模式空地不补种：新增 can_plant 状态、独立补种阶段、价格缓存兜底、无利润补种开关，动物养殖改用 breed
- **v1.4** 网络层优化（连接复用/分阶段超时/重试/友好错误提示）
- **v1.3** 农场请求超时 15s → 30s
- **v1.2** 新增拾刻（PTSKit）站点

### PTAutoTasker
- **v3.0.0** 移植为 MoviePilot V3 原生插件（`plugins.v3/ptautotasker/`），导入层兼容 V3 SDK 并保留旧路径回退；同步 v1.5.1 全部修复
- **v1.5.1** 非 JSON 响应诊断（`Expecting value` 附带状态码/Content-Type/片段）；POST 防重复扣票重试策略；自由农场「认领人数已达上限」改判失败
- **v1.5.0** 网络层优化；躺平抽奖批量 100 → 25（单请求耗时降至 1/4）
- **v1.4.0** 全局超时 10s → 30s，躺平抽奖 60s → 120s
- **v1.3.0** 躺平抽奖单独放宽超时
- **v1.2.9** 全局超时 5s → 10s

### GroupChatZone
- **v2.3.4** 新增库非喊话功能

### BaoziLottery
- **v3.0.14** 回收失败不再暂停：单次未完成（复核未通过/网络异常/读取失败）只记录，后续抽奖触发继续重新读库存回收，已确认数量照常累计；离线测试 418 passed
- **v3.0.13** 改为固定抽奖间隔：不再按响应时长排队，站点拒绝时不再 10/20/40 秒指数退避，统一按配置间隔重试且不计抽奖/魔力；离线测试 417 passed
- **v3.0.12** 移植并修复临时邀请回收复核误报：库存文本滞后时改用到账/表单消失/成功提示多信号确认；离线测试 417 passed

---

## 致谢

- **GroupChatZone** — 上游：[KoWming/MoviePilot-Plugins](https://github.com/KoWming/MoviePilot-Plugins)
- **FarmAuto** — 上游作者 bfjy
- **PTAutoTasker** — 上游：[tmzg0000/MoviePilot-Plugins](https://github.com/tmzg0000/MoviePilot-Plugins)（原作者 tmzg0000，基于 PTAutoTask / liuyunfz 演进）
- **BaoziLottery** — 上游：[JinxJie/MoviePilot-Plugins](https://github.com/JinxJie/MoviePilot-Plugins)（`plugins.v3/baozilottery`）

本仓库仅存放个人自用版本，如有问题欢迎反馈。
