/** Resolve Wiki references within the current project's parsed Markdown only. */
export function remarkProjectWiki(pages) {
  const titles = new Map(pages.map(page => [page.topic_key, page.title]));
  return () => tree => {
    function walk(node) {
      if (!node.children || node.type === "link" || node.type === "linkReference") return;
      node.children = node.children.flatMap(child => {
        if (child.type !== "text") { walk(child); return [child]; }
        const result = [];
        let offset = 0;
        for (const match of child.value.matchAll(/\[\[([a-z][a-z0-9-]{0,70})(?:\|([^\]\n]+))?\]\]/g)) {
          if (!titles.has(match[1])) continue;
          if (match.index > offset) result.push({ type: "text", value: child.value.slice(offset, match.index) });
          result.push({ type: "link", url: `#wiki/${match[1]}`, children: [{ type: "text", value: match[2] ?? titles.get(match[1]) }] });
          offset = match.index + match[0].length;
        }
        if (!result.length) return [child];
        if (offset < child.value.length) result.push({ type: "text", value: child.value.slice(offset) });
        return result;
      });
    }
    walk(tree);
  };
}
