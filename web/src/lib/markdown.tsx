// Minimal markdown for trusted, versioned content (briefs, notices): headings, lists, tables,
// paragraphs, **bold**, *italic* and `code`. Renders React elements only; never injects HTML.
import { Fragment, type ReactNode } from "react";

function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)/g).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={i}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={i}>{part.slice(1, -1)}</code>;
    if (part.length > 2 && part.startsWith("*") && part.endsWith("*")) return <em key={i}>{part.slice(1, -1)}</em>;
    return <Fragment key={i}>{part}</Fragment>;
  });
}

const LIST = /^\s*([-*]|\d+[.)])\s+/;
const HEADING = /^(#{1,4})\s+(.*)$/;
const TABLE = /^\s*\|/;
const cells = (row: string) =>
  row
    .trim()
    .replace(/^\||\|$/g, "")
    .split("|")
    .map((c) => c.trim());

export function Markdown({ source }: { source: string }) {
  const lines = source.replace(/\r/g, "").split("\n");
  const out: ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = out.length;
    const heading = HEADING.exec(line);
    if (!line.trim()) {
      i++;
    } else if (heading) {
      const Tag = `h${Math.min(heading[1].length + 1, 4)}` as "h2" | "h3" | "h4";
      out.push(<Tag key={key}>{inline(heading[2])}</Tag>);
      i++;
    } else if (TABLE.test(line)) {
      const rows: string[][] = [];
      while (i < lines.length && TABLE.test(lines[i])) {
        if (!/^\s*\|[\s|:-]+\|\s*$/.test(lines[i])) rows.push(cells(lines[i]));
        i++;
      }
      const [head, ...body] = rows;
      out.push(
        <table key={key}>
          <thead>
            <tr>
              {head.map((c, j) => (
                <th key={j}>{inline(c)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {body.map((r, j) => (
              <tr key={j}>
                {r.map((c, k) => (
                  <td key={k}>{inline(c)}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>,
      );
    } else if (LIST.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items: ReactNode[] = [];
      while (i < lines.length && LIST.test(lines[i])) {
        let text = lines[i].replace(LIST, "");
        i++;
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !LIST.test(lines[i])) {
          text += ` ${lines[i++].trim()}`;
        }
        items.push(<li key={items.length}>{inline(text)}</li>);
      }
      out.push(ordered ? <ol key={key}>{items}</ol> : <ul key={key}>{items}</ul>);
    } else {
      const para: string[] = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !HEADING.test(lines[i]) &&
        !TABLE.test(lines[i]) &&
        !LIST.test(lines[i])
      ) {
        para.push(lines[i++].trim());
      }
      out.push(<p key={key}>{inline(para.join(" "))}</p>);
    }
  }
  return <div className="md">{out}</div>;
}
