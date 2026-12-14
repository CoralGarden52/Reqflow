# ReqFlow 混合检索与公开数据集评测

项目 Wiki 现在接入 `BM25 + Dense → RRF → 父文档去重 → 图谱/原始证据扩展 → Agent 读取原文`。检索实现与评测共用 `reqflow/retrieval/`，不是单独的 benchmark 算法。

## 当前实测结果

完整结果见 [SciFact 实测报告](results/scifact/REPORT.zh-CN.md)，包含三组对照表、图表、冷启动建库与真实 API 计时。逐例结果位于 `results/scifact/predictions.jsonl`，汇总与指纹位于 `summary.json`。

主报告记录最终代码的复现运行，已完成的文档/查询向量会命中缓存。首次从零调用 API 的建库记录另存为 [cold_run.summary.json](results/scifact/cold_run.summary.json)：6,323 个文档块通过 198 个 API 批次完成，向量阶段墙钟耗时 61.99 s；300 条查询通过 10 个批次完成，耗时 3.07 s。两次检索质量应一致，耗时分别记录。

2026-12-02 使用 `.env` 中的 `BAAI/bge-m3` 真实 Embedding API，对 BEIR SciFact 全部 **5,183 篇文档、300 条官方 test 查询**进行检索评测。没有以金标筛选语料、没有训练或根据 test 调参。该数据集为英文科学论断检索，结果不能直接代表中文项目知识库或答案生成质量。

| 方法 | Recall@5 | Recall@10 | Recall@20 | MRR@10 | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| BM25 | 70.44% | 75.32% | 80.70% | 0.5906 | 0.6263 |
| BGE-M3 向量 | 73.79% | 79.34% | 83.69% | 0.6167 | 0.6515 |
| BM25 + BGE-M3 + RRF | 73.86% | 79.95% | 85.81% | 0.6365 | 0.6708 |

这次 RRF 相比 BM25 的 Recall@10 提高 **4.63 个百分点**；相比纯向量提高 **0.61 个百分点**。保留全部消融结果，不把单次混合检索结果当作所有数据集上的普遍结论。

## 安装与运行

从仓库根目录执行：

```powershell
cd D:\github\Reqflow
.venv\Scripts\python.exe -m pip install -e '.[rag-eval]'
.venv\Scripts\python.exe -m evaluation.rag.run --env-file .env --output evaluation/rag/results/scifact
```

`.env` 需提供四个配置，不必把密钥粘贴到命令行：

```dotenv
EMBEDDING_BASE_URL=https://api.siliconflow.cn/v1
EMBEDDING_API_KEY=<your-key>
EMBEDDING_MODEL=BAAI/bge-m3
EMBEDDING_DIMENSIONS=1024
```

`--env-file` 显式读取指定文件的配置，不改写文件，也不使用其他项目的密钥。首轮需要联网下载数据集并调用 Embedding API，按 Provider 实际规则计费；缓存重跑复用已完成向量。`--live-latency-samples 20` 默认对前 20 条 test 查询绕过缓存重新测单条 API 延迟，可设为 `0` 关闭这部分调用。`--limit 10` 仅用于小样本调试，不减少语料库；不可把其结果混称完整 test 成绩。完整报告已归档，新的实验可另设输出目录，避免覆盖历史耗时。

## 检索实现

| 环节 | 实现 |
|---|---|
| 分块 | `cl100k_base` 的 384-token 正文窗口、64-token 重叠；附带标题前缀，保留原文字符偏移和稳定内容标识 |
| 稀疏召回 | 成熟 `rank-bm25` 的 BM25Okapi 默认参数；英文词项、中文双字词，保留词频 |
| 稠密召回 | 真实 OpenAI-compatible Embedding API；向量校验、L2 归一化、NumPy 精确余弦检索 |
| 融合 | 每路 Top-100 chunk 候选，`RRF(d) = Σ 1 / (60 + rank(d))`，无需直接混合不同量纲分数 |
| 聚合 | 按融合后的首个 chunk 为父来源去重；Wiki 再按链接、关系和来源引用补齐依据，模型分页读取完整父文档 |
| 缓存 | SQLite WAL，每项目独立目录；endpoint/model/dimensions/encoding + 内容哈希确定向量键，批量 32、并发 4；逐批落盘可续跑 |
| 权限 | 检索只接受当前查询的授权来源快照；缓存不保存来源正文、不是可检索的全局文档库，删除/排除的来源不会从旧缓存复活 |
| 可核对性 | Wiki 的临时 `index.md` 包含命中来源、chunk 偏移、分路排名/分数与计时；现有“实际读取正文才能引用”的验证不变 |

Wiki 接入在 `reqflow/projects/wiki_query.py` / `wiki_retrieval.py`。完整配置存在时自动启用混合检索；完全未配置时保留原关键词/图谱路径；配置不完整、API 失败或向量异常会明确失败，不伪装成有效向量。检索与 Embedding 批次通过 `asyncio.to_thread` 离开主事件循环。

项目缓存位置是 `libraries/<project_id>/.retrieval/embeddings.sqlite3`。评测的公开语料与向量缓存放在被 Git 忽略的 `evaluation/rag/.cache/`，与日常项目数据分离。当前使用本地精确检索，不额外运行向量数据库，也不声称具备大型 ANN 索引的规模能力。每次 Wiki 查询按当前快照重建 BM25/内存索引、复用向量缓存；报告中预建索引上的查询延迟不包含这段重建时间。

`.env` 没有独立 Rerank 配置，本次没有调用 Cross-encoder 重排；RRF 是排名融合，不将它包装成已接入独立重排模型。

## 评测口径

- 正例由官方 `qrels/test.tsv` 给出，共 339 条 query-document 相关性标注。排序先按父文档去重，再与文档级金标比较。
- 提供 Recall@1/5/10/20、Hit@1/5/10/20、Precision@1/5/10/20、MRR@10 和 nDCG@10，按全部测试查询宏平均。失败查询以空排名计分并单独记录错误数，不从分母删除。
- Recall 计算找回多少相关文档；Hit 计算是否至少找回一个。多个相关文档时二者不同，不能把 Hit 当 Recall。
- 延迟分为分块/BM25 建库、文档向量、批量查询向量、预计算 query 向量后的检索，以及绕过缓存的单条 Embedding + 检索。最后一种依然不含 LLM 回答、Wiki 快照导出或每次查询的索引重建。
- 数据下载固定 SHA256，报告保存 corpus/query/qrels、算法代码指纹、包版本、运行时间与全部参数，逐例轨迹保留各路分数与排名。

验证命令：

```powershell
.venv\Scripts\python.exe -m pytest tests/knowledge tests/embedding tests/gateway/test_wiki_hybrid_retrieval.py tests/gateway/test_project_wiki_knowledge.py -q
```

## 参考来源

- [RAGFlow](https://github.com/infiniflow/ragflow)：参考本地 `internal/service/nlp/retrieval.go` 的双路候选、权限过滤、候选上限和分阶段处理，以及 `test/benchmark/retrieval.py` 的耗时/错误记录。没有复制 Go 检索器，也没有声称 RRF 来自该实现。
- [rank_bm25](https://github.com/dorianbrown/rank_bm25)：BM25 直接复用其库实现。
- [BEIR](https://github.com/beir-cellar/beir)：使用其公开 SciFact 归档和官方 test qrels，脚本内固定下载地址与校验和。
