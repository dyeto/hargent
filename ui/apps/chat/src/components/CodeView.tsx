import { Highlight, themes } from "prism-react-renderer";

/** Pretty JSON for an object, an array or a string holding one; null for anything else. */
export function asJson(value: unknown): string | null {
  if (value !== null && typeof value === "object") return JSON.stringify(value, null, 2);
  if (typeof value !== "string") return null;
  const text = value.trim();
  if (!(text.startsWith("{") || text.startsWith("["))) return null;
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return null;
  }
}

/** A tool's arguments or result: highlighted when it is JSON, plain text otherwise. */
export function CodeView({ value, className = "", error = false }: { value: unknown; className?: string; error?: boolean }) {
  const json = error ? null : asJson(value);
  if (json === null) {
    const text = typeof value === "string" ? value : String(value);
    return <pre className={`overflow-auto whitespace-pre-wrap ${error ? "text-red-700" : "text-zinc-700"} ${className}`}>{text}</pre>;
  }
  return (
    <Highlight theme={themes.github} code={json} language="json">
      {({ tokens, getLineProps, getTokenProps }) => (
        <pre className={`overflow-auto whitespace-pre-wrap ${className}`} style={{ background: "transparent" }}>
          {tokens.map((line, i) => (
            <div key={i} {...getLineProps({ line })}>
              {line.map((token, j) => (
                <span key={j} {...getTokenProps({ token })} />
              ))}
            </div>
          ))}
        </pre>
      )}
    </Highlight>
  );
}
