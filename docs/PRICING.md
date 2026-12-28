# Cost estimates · 费用估算

The [bundled table](../agentop/pricing.py) is an offline snapshot reviewed on **2026-12-28**. Agentop estimates USD from the usage counters it receives. The same estimate controls the proxy budget. Missing usage can delay a trip. A response can take the total past the threshold before the next request is blocked.

[内置费率表](../agentop/pricing.py) 于 **2026-12-28** 核对，运行时不会联网更新。代理按已上报的用量估算美元费用，并以此判断是否熔断。缺少用量字段时可能少算。响应结束后才结算，最后一次请求可能让总额超出预算。实际费用以账单为准。

## Override rates · 自定义费率

Pass `--prices prices.json` to the process hosting the proxy or log reader. The keys match the model ID recorded from the response or log, which may include a date or provider. Each row gives USD per million tokens in this order — ordinary input, cache read, output, cache write.

在启动代理或日志监听的命令中添加 `--prices prices.json`。键名依据响应或日志里实际记录的模型 ID，可能包括版本日期或厂商名。每行依次填写普通输入、缓存读取、输出、缓存写入的每百万 Token 美元单价。

Example contract rates · 以下为虚构的合同价示例

```json
{
  "gpt-5": [10, 1, 50, 10],
  "acme/model-*": [2, 0.2, 9, 2],
  "acme/model-mini-*": [1, 0.1, 3, 1],
  "*": [3, 0.3, 12, 3]
}
```

| Priority | Rule | 匹配规则 |
|---|---|---|
| 1 | Exact, case-sensitive full ID in the file | 完整 ID，区分大小写，保留厂商前缀 |
| 2 | A model ending in `:free` gets zero token rates | 名称以 `:free` 结尾时按零价估算 |
| 3 | Explicit prefix with one trailing `*`. Longest literal prefix wins | 自定义前缀末尾加一个 `*`，最长前缀优先 |
| 4 | Built-in ID, then its longest separator-bounded prefix, after normalization | 内置表会忽略大小写、处理厂商前缀，优先精确匹配，再按分隔符匹配最长前缀 |
| 5 | The file's standalone `*` | 用户指定的兜底价 |
| 6 | `DEFAULT_RATES` marked as sample | 默认示例价 |

With the example above, `gpt-5-mini` retains its built-in rate. To cover variants, explicitly add `gpt-5-*`. To cover names starting with `openai/gpt-5-`, add `openai/gpt-5-*`. An exact override also takes precedence over `:free`.

上例不会改动 `gpt-5-mini` 的费率。需要覆盖变体时，显式写 `gpt-5-*`。对于带厂商名的 ID，可用 `openai/gpt-5-*`。完整 ID 也可以覆盖 `:free` 规则。

## Sources and assumptions · 核对来源与边界

| Provider | Reference and scope | 核对范围 |
|---|---|---|
| Anthropic | [Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing) · Standard text rates for listed 4.x and 5.x models. Short writes use the five-minute rate. The engine prices explicit one-hour writes at twice ordinary input. | 4.x 和 5.x 表内机型按标准文本费率，短写入按 5 分钟计，明确标识的 1 小时写入按普通输入两倍计。Haiku 5.5 使用不超过 10 万输入 Token 的档位。 |
| OpenAI | [API pricing](https://developers.openai.com/api/docs/pricing) and [model pages](https://developers.openai.com/api/docs/models), including [5.4 mini](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [5.4 nano](https://developers.openai.com/api/docs/models/gpt-5.4-nano), [6 Astra](https://developers.openai.com/api/docs/models/gpt-6-astra) and [6.2 Astra](https://developers.openai.com/api/docs/models/gpt-6.2-astra). Standard short context, short cache retention where listed. | 按标准短上下文和短缓存费率估算。不会自动切换长上下文、长缓存或加速档位。 |
| Google | [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing) · Paid standard text input, cache reads and text output. The [3.8 Flash rate](https://aistudio.google.com/docs/pricing#gemini-3.8-flash) in this snapshot expires on 2026-12-31. | 付费标准文本档，不含缓存存储时长费用。3.8 Flash 当前表内价格适用至 2026-12-31，之后请更新或覆盖。 |
| DeepSeek | [Model pricing](https://api-docs.deepseek.com/quick_start/pricing/) · Legacy aliases are samples. Check the actual model and peak period. | 旧别名使用示例价，需按模型和时段核对。 |
| Qwen | [Alibaba Cloud Model Studio](https://www.alibabacloud.com/help/en/model-studio/model-pricing) · Verify variant, region and token tier. | 按具体版本、区域和上下文档位单独核对。 |

The `SAMPLE_MODELS` set in the table lists aliases and older rows without a confirmed single rate. These rows and their matched variants raise `sample_rate` even though the model name is recognized. Use a specific override to replace them. Where a provider lists no separate cache write or cache read price, the table uses the ordinary input rate for that field. Only cache categories identified by the parser can be billed separately.

费率表的 `SAMPLE_MODELS` 列出缺少统一核实价格的旧机型和别名。匹配到这些内置行及其变体时，会标记 `sample_rate`。请用具体 ID 或显式通配规则覆盖。厂商没有单列缓存写入或读取价格时，对应列沿用普通输入价。只有解析器能识别的缓存类别才会单列计费。

The estimator omits automatic context-tier changes, audio and image surcharges, tool charges, regional premiums, batch discounts, reseller pricing and taxes. Logged token costs are API equivalents. Subscription limits come from separate quota readers.

估算未自动计入上下文阶梯变化、音频图像附加费、工具调用费、区域加价、批处理折扣、渠道差价和税费。订阅会话的 Token 费用表示按 API 计费时的估算，订阅剩余额度由独立数据源提供。
