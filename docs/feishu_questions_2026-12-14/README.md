# 飞书截图识别存档

文档：DoVideoAI - Video Agent 副本  
来源：https://my.feishu.cn/wiki/CwbNwCEffikzLWkSQBWc0eOpnfd  
采集日期：2026-12-14  
浏览器：Microsoft Edge

- [问题清单](问题清单.md)：91 个 Q 编号条目和 12 条正文提问，按章节排列，逐条附截图链接。
- [截图识别正文](截图识别正文.md)：截图可见文字拼接去重，含问题、回答和示例。
- [纯文本版](截图识别正文.txt)：便于检索和继续整理。
- [截图目录](screenshots/)：54 张正文截图、1 张底部复核截图、5 张目录截图和1张访问页截图。
- [采集清单](capture_manifest.json)：截图位置和采集信息。
- `ocr/`：各截图的文字、坐标和识别置信度。

原文中四条子问题 Q4.1、Q1.1、Q5.1、Q6.1 一并保留。Embedding 章节原文从 Q8 跳至 Q10，未补造 Q9。

识别文本已移除指定姓名及水印，并修正题号和题目跨行识别。原始截图保留用于核对。代码块横向超出视口的回答未展开；问题标题已核对。正文其余文字为 OCR 结果，可能有个别识别差异。

OCR 使用 [RapidOCR](https://github.com/RapidAI/RapidOCR) 在本地处理图片。未从飞书接口或网页文本节点提取正文。
