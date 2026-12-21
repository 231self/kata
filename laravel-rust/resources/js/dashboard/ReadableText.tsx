import type { ReactNode } from "react";

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return <strong key={index}>{part.slice(2, -2)}</strong>;
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return <code key={index}>{part.slice(1, -1)}</code>;
    }
    return part;
  });
}

export function readableTitle(text: string) {
  const line = text.split(/\r?\n/).map((item) => item.trim()).find(Boolean) ?? text;
  return line.replace(/^#{1,6}\s+/, "").replace(/\*\*/g, "").replace(/`/g, "").trim();
}

export function ReadableText({ text, className }: { text: string; className: string }) {
  const blocks: ReactNode[] = [];
  let list: string[] = [];
  const flush = () => {
    if (!list.length) return;
    const items = list;
    list = [];
    blocks.push(<ul key={`list-${blocks.length}`}>{items.map((item, index) =>
      <li key={index}>{inline(item)}</li>)}</ul>);
  };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    if (line.startsWith("- ") || line.startsWith("* ")) {
      list.push(line.slice(2).trim());
      continue;
    }
    flush();
    const heading = line.match(/^(#{1,6})\s+(.*)$/);
    if (heading) {
      const Tag = heading[1].length >= 4 ? "h5" : "h4";
      blocks.push(<Tag key={`heading-${blocks.length}`}>{inline(heading[2])}</Tag>);
    } else {
      blocks.push(<p key={`paragraph-${blocks.length}`}>{inline(line)}</p>);
    }
  }
  flush();
  return <div className={`readable-text ${className}`}>{blocks}</div>;
}
