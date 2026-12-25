**源头中转 [yeclaw.cc](https://www.yeclaw.cc/?aff=NQ7VQ4Q8)**

# Sub2API 财务利润分析系统

**v0.2.32**　[下载独立 ZIP](https://github.com/yeclaw-ZJG/sub2api-profit/releases/download/v0.2.32/sub2api-profit-v0.2.32.zip) · [SHA-256](https://github.com/yeclaw-ZJG/sub2api-profit/releases/download/v0.2.32/sub2api-profit-v0.2.32.zip.sha256) · [发布记录](https://github.com/yeclaw-ZJG/sub2api-profit/releases/tag/v0.2.32)

下载 ZIP 和同名校验文件，在两份文件所在的目录执行以下命令。后面的示例均从解压后的项目目录运行。

```sh
set -eu
sha256sum -c sub2api-profit-v0.2.32.zip.sha256
unzip sub2api-profit-v0.2.32.zip
cd sub2api-profit-v0.2.32
sha256sum -c SHA256SUMS
```

新增只读列权限预检。报表沿用每笔用量落账时的金额和倍率，8K 图片价格变化不会改写历史利润。沿用原只读角色和赠金参数，升级后先比对同一已结束时间窗。

从 Sub2API 的调用账本生成全站和分组毛利报表，回答三个问题。哪些分组盈利？赠金消耗了多少？管理和订阅调用产生了多少成本？

按日、周、月或自定义区间统计。离线 HTML 适合浏览，CSV 方便在表格里核对，JSON 保留精确十进制金额。只需读取三张表，不改主程序，无需其他扩展。已在 **Sub2API v0.2.32 和 PostgreSQL 17** 验证。

## 一分钟试用

从 [独立下载页](https://github.com/yeclaw-ZJG/sub2api-profit/releases) 取得 ZIP 和对应校验文件，解压进入目录。使用 Python 3.10 或更高版本。

```sh
sha256sum -c SHA256SUMS
python3 profit.py --demo --out ../demo-report
```

打开 `../demo-report/index.html`。演示使用合成分组，不联网、不读数据库。示例有 6,900 笔调用，钱包实扣 695.80，扣除 15.80 注册赠金后，付费收入 680.00。上游成本为 487.08，调用毛利为 **192.92**。两笔未归属记录仍计入全站。

## 接入自己的 Sub2API

**1. 准备只读账号。** 在已有数据库中用专用报表角色，交由数据库管理员按需分配连接权限、`public` 的使用权限及下列列级权限。示例中的 `report_reader` 应替换为自己的已有角色。程序自身从不执行授权。

```sql
GRANT SELECT (id, created_at, user_id, group_id, billing_type, actual_cost,
              total_cost, account_stats_cost, account_rate_multiplier)
ON public.usage_logs TO report_reader;
GRANT SELECT (id, role, created_at) ON public.users TO report_reader;
GRANT SELECT (id, name, deleted_at) ON public.groups TO report_reader;
```

**2. 装依赖并设置连接。** 使用独立虚拟环境。用受保护的 pgpass 文件或服务管理器提供密码。跨主机连接请按自己的证书配置 TLS。示例地址与库名仅用于说明。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
export PGHOST=postgres.example.org PGPORT=5432 PGDATABASE=sub2api PGUSER=report_reader
export PGSSLMODE=verify-full
```

**升级前核对只读权限。** 设置好 PostgreSQL 连接后，可用与程序相同的数据库角色执行 [preflight.sql](preflight.sql)。脚本只检查所需字段是否存在且可读，不读取任何业务行。预检不修改数据库，也不会自行授权。出现缺列或权限错误时先检查库名、角色和上面的授权清单。

```sh
psql -X -v ON_ERROR_STOP=1 -f preflight.sql
```

命令成功且最后显示 `READY` 后，再运行实际查询。预检不判断数据库版本或业务数据是否充足。

**3. 生成报告。** 默认统计 UTC 当天。`--timezone` 决定自然日、周一和月初边界。区间含开始、不含截止。自定义时间必须带时区，省略截止时刻时采用数据库事务开始时间。`--names` 可显示分组当前名称，默认使用编号。未传 `--out` 时只向标准输出写 JSON。

```sh
python profit.py --database --period day --timezone Asia/Shanghai --out ../reports/today
python profit.py --database --period week --timezone Asia/Shanghai --out ../reports/week
python profit.py --database --period month --timezone Asia/Shanghai --names --out ../reports/month
python profit.py --database --start 2026-01-01T00:00:00+08:00 \
  --end 2026-02-01T00:00:00+08:00 --timezone Asia/Shanghai --out ../reports/january
```

每次运行使用一次只读、一致性快照。查询最多等待 45 秒，锁等待上限 800 毫秒。大站可先缩短区间或接入只读副本。运行失败时先检查退出码，旧文件可能仍然存在。输出目录含经营数据，请设为私有。重复使用同一目录将替换 `index.html`、`groups.csv`、`profit.json`，需要保留快照时按日期分目录。

## 核算规则

| 指标 | 口径 |
| --- | --- |
| 钱包实扣 | 已知且当前非管理员的用户，`billing_type = 0`，合计 `actual_cost` |
| 付费收入 | 钱包实扣扣除本期分摊的注册赠金 |
| 历史上游成本 | 每行 `COALESCE(account_stats_cost, total_cost) × COALESCE(account_rate_multiplier, 1)`。使用请求发生时的倍率。真实 0 成本会保留 |
| 调用毛利 | 付费收入减去全部上游成本，包括管理员、订阅、赠金、未知用户产生的成本 |
| 毛利率 | 毛利除以付费收入。收入小于或等于 0 时留空 |
| 分组 | 按请求时的 `group_id` 归集。分组缺失和已删除的请求归入「未归属」。无调用的分组不占行 |

管理员、订阅等非钱包扣费与未知用户扣费单列。全站总计由数据库独立聚合，导出前按每列核验分组之和。CSV 的「总计」行不要再次参与分组求和。缺历史倍率按 1 估算并计数，缺金额、负值和归属不明也会提示。网页只做展示舍入，精确核账请读取 JSON 中的金额字符串。结果沿用站内计费单位，没有汇率换算。

### 可选的注册赠金

默认赠金为零。仅当能够确认某时间段的新用户都获得相同注册赠金，且历史调用记录完整时才启用。例如，下面假设 1 月注册的每人获赠 2 个计费单位，统计 2 月消费。

```sh
python profit.py --database --start 2026-02-01T00:00:00Z --end 2026-03-01T00:00:00Z \
  --gift 2 --gift-from 2026-01-01T00:00:00Z --gift-until 2026-02-01T00:00:00Z \
  --out ../reports/february
```

先扣除此用户在窗口之前的累计钱包消费，再将剩余可用赠金按 `created_at, id` 逐笔分配给正向消费。每位用户跨分组共用一份额度，抵扣合计不超过本期非负净实扣。若出现冲销，应复核退款时间和实际赠金回收。此估算不追溯独立活动码或逐人赠送事件。

## 局限与验证

- 本报表衡量调用账面毛利。订阅销售、充值到账、退款单、折扣充值差额、支付手续费和服务器等账外收支需另行核对。归属角色取自当前用户表。历史清理、角色调整或延迟入账可能影响重算结果。
- 集成验证使用官方 307 份数据库迁移、受限只读角色和 909 条合成流水。日、周、月各两轮与原核算查询比对，覆盖时间边界、同一时刻跨组分摊、负数、零倍率及缺失倍率。另有 8 项权限和结构检查与 15 项离线单测，覆盖精度、时区、错误处理、导出和对账。Windows 等缺少系统时区库的环境可通过 requirements.txt 安装 tzdata。
- 停用时停止调用脚本即可。工具不创建表、视图、触发器或后台任务。SQL 见 [profit.sql](profit.sql)，由脚本绑定参数。许可见 [NOTICE.md](NOTICE.md)。
