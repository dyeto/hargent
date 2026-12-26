import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import type { CodeHeaderProps, SyntaxHighlighterProps } from "@assistant-ui/react-markdown";
import { Check, Copy } from "lucide-react";
import { Highlight, themes } from "prism-react-renderer";
import { useState } from "react";
import remarkGfm from "remark-gfm";

export function MarkdownText() {
  return (
    <MarkdownTextPrimitive
      remarkPlugins={[remarkGfm]}
      className="prose prose-sm prose-zinc max-w-none prose-pre:m-0 prose-pre:bg-transparent prose-pre:p-0 prose-table:text-sm"
      components={{ CodeHeader, SyntaxHighlighter }}
    />
  );
}

function CodeHeader({ language, code }: CodeHeaderProps) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="not-prose mt-3 flex items-center justify-between rounded-t-lg bg-zinc-100 px-3 py-1.5 text-xs text-zinc-500">
      <span>{language || "text"}</span>
      <button
        className="flex items-center gap-1 hover:text-zinc-900"
        onClick={async () => {
          await navigator.clipboard.writeText(code);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        }}
      >
        {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
        {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

function SyntaxHighlighter({ language, code }: SyntaxHighlighterProps) {
  return (
    <Highlight theme={themes.github} code={code.replace(/\n$/, "")} language={language || "text"}>
      {({ tokens, getLineProps, getTokenProps }) => (
        <pre className="not-prose mb-3 overflow-x-auto rounded-b-lg border border-t-0 border-zinc-100 bg-zinc-50 p-3 text-xs leading-relaxed">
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
