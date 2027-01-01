# 有了回执，还要再问一次模型吗？

[打开逐项对照](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto)　·　[下载配对明细](receipts.csv)　·　[关闭时的原始记录](../../reports/receipt-v5-off/)　·　[开启时的原始记录](../../reports/receipt-v5-on/)

这次用同一个本机模型跑了 24 对模拟商城任务。开启后，程序直接从回执整理了 21 次答案。两组共同通过 24 对，新通过 0 对，新失败 0 对。

## 全部任务的开销

| 指标 | 关闭 | 开启 | 开启减关闭 | 相对变化 |
|---|---:|---:|---:|---:|
| 独立核验通过 | 24 | 24 | +0 | 0% |
| 模型调用次数 | 153 | 132 | -21 | -13.7% |
| 输入 Token | 144,697 | 125,068 | -19,629 | -13.6% |
| 输出 Token | 8,762 | 7,466 | -1,296 | -14.8% |
| 总 Token | 153,459 | 132,534 | -20,925 | -13.6% |
| 模型收到的图片 | 6 | 6 | +0 | 0% |
| 浏览器动作 | 129 | 129 | +0 | 0% |
| 业务写入 | 21 | 21 | +0 | 0% |
| 重复提交 | 0 | 0 | +0 | — |
| 本机整理答案 | 0 | 21 | +21 | — |
| 总耗时（毫秒） | 471,946 | 386,801 | -85,145 | -18.0% |

逐对看，总 Token 下降 21 对、不变 3 对、增加 0 对。每对用量变化的中位数为 -1,007.0 Token。用量来自服务端逐次计数。两轮先关后开，缓存、冷启动和本机负载都会影响耗时，不能据此承诺提速幅度。

## 哪些差异来自最后一步？

| 分组 | 任务对 | 调用变化 | Token 变化 |
|---|---:|---:|---:|
| 仅替换末步 | 21 | -21 | -20,925 |
| 前序也有变化 | 0 | +0 | +0 |
| 其他 | 3 | +0 | +0 |

前两组要求双方都通过，关闭时最后一步调用一次模型，开启时最后一步为本机整理。对比此前的页面标题、动作、控件名、输入、感知通道和操作结果。仅替换末步指这些字段一致，模型的措辞和内部状态仍可能不同。其他组保留跨页比较、未触发和未共同通过的任务。

| 任务与种子 | 通过（关 / 开） | 分组 | 调用（关 / 开） | Token（关 / 开） |
|---|---|---|---:|---:|
| [筛选背包 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/backpack/7411) | 是 / 是 | 仅替换末步 | 7 / 6 | 6,884 / 5,836 |
| [按颜色选帐篷 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/color/7411) | 是 / 是 | 仅替换末步 | 6 / 5 | 6,557 / 5,568 |
| [查询物流 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/tracking/7411) | 是 / 是 | 仅替换末步 | 5 / 4 | 4,153 / 3,235 |
| [跨页使用优惠 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/coupon/7411) | 是 / 是 | 仅替换末步 | 11 / 10 | 11,465 / 10,373 |
| [预约观星活动 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/booking/7411) | 是 / 是 | 仅替换末步 | 9 / 8 | 8,163 / 7,232 |
| [比较背包净重 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/compare/7411) | 是 / 是 | 其他 | 5 / 5 | 4,827 / 4,827 |
| [添加露营灯 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/lantern/7411) | 是 / 是 | 仅替换末步 | 6 / 5 | 5,494 / 4,452 |
| [识别蓝色色样 · 7411](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/blue/7411) | 是 / 是 | 仅替换末步 | 7 / 6 | 7,723 / 6,663 |
| [筛选背包 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/backpack/7481) | 是 / 是 | 仅替换末步 | 6 / 5 | 5,990 / 4,977 |
| [按颜色选帐篷 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/color/7481) | 是 / 是 | 仅替换末步 | 6 / 5 | 6,908 / 5,891 |
| [查询物流 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/tracking/7481) | 是 / 是 | 仅替换末步 | 4 / 3 | 3,416 / 2,530 |
| [跨页使用优惠 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/coupon/7481) | 是 / 是 | 仅替换末步 | 9 / 8 | 9,123 / 8,067 |
| [预约观星活动 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/booking/7481) | 是 / 是 | 仅替换末步 | 8 / 7 | 7,344 / 6,413 |
| [比较背包净重 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/compare/7481) | 是 / 是 | 其他 | 4 / 4 | 4,050 / 4,050 |
| [添加露营灯 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/lantern/7481) | 是 / 是 | 仅替换末步 | 5 / 4 | 4,658 / 3,662 |
| [识别蓝色色样 · 7481](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/blue/7481) | 是 / 是 | 仅替换末步 | 6 / 5 | 6,945 / 5,926 |
| [筛选背包 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/backpack/7563) | 是 / 是 | 仅替换末步 | 6 / 5 | 5,871 / 4,854 |
| [按颜色选帐篷 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/color/7563) | 是 / 是 | 仅替换末步 | 6 / 5 | 6,855 / 5,841 |
| [查询物流 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/tracking/7563) | 是 / 是 | 仅替换末步 | 4 / 3 | 3,413 / 2,530 |
| [跨页使用优惠 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/coupon/7563) | 是 / 是 | 仅替换末步 | 10 / 9 | 10,510 / 9,448 |
| [预约观星活动 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/booking/7563) | 是 / 是 | 仅替换末步 | 8 / 7 | 7,343 / 6,412 |
| [比较背包净重 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/compare/7563) | 是 / 是 | 其他 | 4 / 4 | 4,036 / 4,036 |
| [添加露营灯 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/lantern/7563) | 是 / 是 | 仅替换末步 | 5 / 4 | 4,786 / 3,785 |
| [识别蓝色色样 · 7563](../receipts.html#reports/receipt-v5-on/pair/receipt-v5-off.auto/receipt-v5-on.auto/blue/7563) | 是 / 是 | 仅替换末步 | 6 / 5 | 6,945 / 5,926 |

## 方法与边界

两组共用 Qwen3-VL-4B、本机 Chromium、自动感知、16 步、180 秒、4 次重规划。三个种子为 7411、7481、7563，各覆盖 8 个既有任务，包括一组带欢迎弹窗的页面。模型温度为 0，输入窗口为 5120。只切换 `--finish-from-receipt`，不启用只读导航复用或提前停止。

订单、预约、购物袋和用券必须有紧邻的可核对操作。重读页面前后保持一致，页面文字与无障碍树都能核对，才会用本机程序整理答案。独立核验仍会读取实际页面和操作记录。比较两件商品重量需要跨页记忆，保留模型作答。测试的是模型与程序协作后的效果。商品、场景和网站均为模拟数据，不能推断真实商城成功率或商业费用。

在项目根目录运行 `.venv/bin/python scripts/check_receipts.py` 可离线重算，或使用 `scripts/reproduce.py reports/receipt-v5-on --out 新目录` 重新调用已配置的模型。

两组的执行代码指纹均为 `eb5b900e09172886d3dd3e9eb75ce287eb98c194e06a050ab2272380af4c358c`。
