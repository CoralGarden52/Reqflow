# ReqFlow RAG 实测报告

运行时间（UTC）：2026-12-02T15:03:12.126085+00:00

数据集：BEIR SciFact 官方 test；完整语料 **5,183 篇**，评测 **300 条查询**，分块 **6,323 个**。
Embedding：`BAAI/bge-m3`，1024 维，真实 API 调用。

| 方法 | Recall@5 | Recall@10 | Recall@20 | Hit@5 | Precision@5 | MRR@10 | nDCG@10 | 检索 P95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| bm25 | 0.7044 | 0.7532 | 0.8070 | 0.7267 | 0.1520 | 0.5906 | 0.6263 | 32.47 |
| dense | 0.7379 | 0.7934 | 0.8369 | 0.7600 | 0.1620 | 0.6167 | 0.6515 | 1.75 |
| hybrid | 0.7386 | 0.7995 | 0.8581 | 0.7633 | 0.1600 | 0.6365 | 0.6708 | 33.60 |

![检索指标](retrieval_metrics.png)

## 口径与复现

- 建索引仅使用 corpus；qrels 只用于确定官方 test 查询及评分，不筛选正例子语料、不用于调参。
- 三组共用 384-token 窗口、64-token 重叠、标题前缀、每路 Top-100 候选；RRF k=60。检索后按父文档去重。
- Recall@K = Top-K 中相关文档数 / 金标相关文档总数；Hit@K 只判断是否至少命中一个。所有查询宏平均。
- nDCG 使用金标相关度及 log2 位置折扣；MRR@10 使用前十个结果中第一个相关文档的倒数排名。
- 表中延迟是预计算 query 向量后的本地检索耗时，不能当作包含网络的端到端延迟。真实单条 API 延迟另列。
- 未配置或调用独立 Cross-encoder 重排；本次指标只表示检索质量，不表示生成答案正确率。
- `predictions.jsonl` 保存逐查询排名、分路分数、金标、指标与错误；`summary.json` 保存指纹、依赖和全部计时。

### 建库与 API 耗时

- 分块与 BM25 建库：2.04 s。
- 文档向量阶段（含缓存读取）：8.12 s，新发 API 批次 0，缓存命中 6323。
- 查询向量阶段（批量）：0.16 s，新发 API 批次 0，缓存命中 300。
- 绕过缓存真实单条 API，20 条：Embedding P50 **347.90 ms**，P95 **826.34 ms**；索引已就绪时，Embedding + 混合检索 P95 **838.41 ms**。
- 以上不含 Wiki 每次查询的内存索引重建、快照导出、原文读取和 LLM 回答耗时，不是完整问答接口延迟。

```powershell
.venv\Scripts\python.exe -m pip install -e '.[rag-eval]'
.venv\Scripts\python.exe -m evaluation.rag.run --env-file .env --output evaluation/rag/results/scifact
```

重复运行会复用 `.cache/embeddings.sqlite3`；首次 API 与缓存重跑分别记账，不合并冒充冷启动结果。

数据下载地址：https://public.ukp.informatik.tu-darmstadt.de/thakur/BEIR/datasets/scifact.zip
归档 SHA256：`536e14446a0ba56ed1398ab1055f39fe852686ecad24a6306c80c490fa8e0165`
