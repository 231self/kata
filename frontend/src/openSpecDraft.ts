const key = "graphlab.openspec-markdown-draft.v1";
export const maxDocumentBytes = 32_768;

export interface OpenSpecDraft {
  markdown: string;
  digest: string | null;
  picked: number[];
}

export function readOpenSpecDraft(): OpenSpecDraft {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? "null") as Partial<OpenSpecDraft> | null;
    if (saved && typeof saved.markdown === "string" && saved.markdown.length <= maxDocumentBytes) {
      return {
        markdown: saved.markdown,
        digest: typeof saved.digest === "string" && /^[a-f0-9]{64}$/.test(saved.digest) ? saved.digest : null,
        picked: Array.isArray(saved.picked) ? Array.from(new Set(saved.picked.filter((id) => Number.isInteger(id) && id > 0))).slice(0, 12) : [],
      };
    }
  } catch { /* Unavailable storage or an invalid draft. */ }
  return { markdown: "", digest: null, picked: [] };
}

export function writeOpenSpecDraft(draft: OpenSpecDraft): boolean {
  try {
    if (draft.markdown) localStorage.setItem(key, JSON.stringify(draft));
    else localStorage.removeItem(key);
    return true;
  } catch { return false; }
}
