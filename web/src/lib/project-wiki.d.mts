interface WikiNode { type: string; value?: string; url?: string; children?: WikiNode[] }
export function remarkProjectWiki(pages: { topic_key: string; title: string }[]): () => (tree: WikiNode) => void;
