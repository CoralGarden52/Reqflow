const kinds = { requirement: "需求", dependency: "依赖", risk: "风险", task: "任务", decision: "决策", open_question: "待确认问题" };
const operations = { create: "", update: "更新", delete: "删除" };
const reference = "(?:(?:wiki|memory|state|note):)?\\b(?:requirement|dependency|risk|task|decision|open_question|msg|cs|run|mem|prj|wiki|doc|note|progress|chat|call|evt|exec|hist)_[a-f0-9]{8,}(?::\\d+)?(?:…|\\.{3})?";
const metadataLine = /^\s*(?:[-*•]\s*)?(?:\*\*|__)?(?:来源(?:消息|编号|ID)?|消息来源|提案(?:号|编号|ID)?|待审批提案|对象(?:编号|ID)|运行(?:编号|ID)|source_refs|target_ref|change_set_id|object_id|run_id)(?:\*\*|__)?\s*[:：].*$/i;
const parentheticalReference = new RegExp("[（(][^()（）\\n]*" + reference + "[^()（）\\n]*[)）]", "g");
const codeReference = new RegExp("`+(?:" + reference + ")`+", "g");
const internalReference = new RegExp(reference, "g");

/** Presentation only: keep the stored response and its evidence unchanged. */
export function projectText(text) {
  return text.split(/\r?\n/).filter(line => !metadataLine.test(line)).join("\n")
    .replace(parentheticalReference, "")
    .replace(codeReference, "")
    .replace(internalReference, "")
    .replace(/提案[ \t]+(?=已)/g, "提案")
    .replace(/\[(requirement|dependency|risk|task|decision|open_question)\/(create|update|delete)\]/g,
      (_, kind, operation) => operations[operation] + kinds[kind] + "：")
    .replace(/[（(]\s*[)）]/g, "")
    .split("\n").map(line => line.trimEnd())
    .filter(line => !/^\s*[-*•]?\s*[,，、;；:：]*\s*$/.test(line) || !line.trim()).join("\n")
    .replace(/\n{3,}/g, "\n\n").trim();
}
