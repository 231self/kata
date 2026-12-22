import type { ReactNode } from "react";

function label(key: string) {
  const words = key.replaceAll("_", " ").replaceAll("-", " ").trim();
  return words ? words[0].toUpperCase() + words.slice(1) : key;
}

function scalar(value: string | number | boolean | null): ReactNode {
  if (value === null) return <span className="readable-muted">None</span>;
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (typeof value === "number") return value.toLocaleString();
  const text = value.trim();
  if (!text) return <span className="readable-muted">Empty</span>;
  if (/^[0-9a-f]{7,64}$/i.test(text)) return <code>{text}</code>;
  if (text.includes("\n")) return <pre className="readable-preformatted">{text}</pre>;
  return text;
}

function Value({ value }: { value: unknown }): ReactNode {
  if (value === null || value === undefined) return <span className="readable-muted">None</span>;
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return scalar(value);
  }
  if (Array.isArray(value)) {
    if (!value.length) return <span className="readable-muted">None</span>;
    if (value.every((item) => item === null || ["string", "number", "boolean"].includes(typeof item))) {
      return <ul className="readable-list">
        {value.map((item, index) => <li key={index}><Value value={item} /></li>)}
      </ul>;
    }
    return <div className="readable-cards">
      {value.map((item, index) => <div className="readable-card" key={index}>
        <Value value={item} />
      </div>)}
    </div>;
  }
  if (typeof value === "object") {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined);
    if (!entries.length) return <span className="readable-muted">None</span>;
    return <dl className="readable-fields">
      {entries.map(([key, item]) => <div key={key}>
        <dt>{label(key)}</dt>
        <dd><Value value={item} /></dd>
      </div>)}
    </dl>;
  }
  return <span className="readable-muted">Unavailable</span>;
}

export function ReadableData({ data, empty = "No details recorded." }: { data: unknown; empty?: string }) {
  if (data === null || data === undefined || (typeof data === "object" && !Array.isArray(data) && !Object.keys(data as object).length)) {
    return <p className="readable-empty">{empty}</p>;
  }
  return <div className="readable-data"><Value value={data} /></div>;
}
