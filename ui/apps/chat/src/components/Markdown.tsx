import { useMessagePartText } from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import type { CodeHeaderProps, SyntaxHighlighterProps } from "@assistant-ui/react-markdown";
import { Check, Code, Copy, Workflow } from "lucide-react";
import { Highlight, themes } from "prism-react-renderer";
import { type ComponentProps, type ReactNode, useEffect, useId, useState } from "react";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";

type PluggableList = NonNullable<ComponentProps<typeof MarkdownTextPrimitive>["remarkPlugins"]>;

const REMARK: PluggableList = [remarkGfm, remarkMath];

export function MarkdownText() {
  const { text } = useMessagePartText();
  const katex = useKatex(hasMath(text));
  return (
    <MarkdownTextPrimitive
      remarkPlugins={REMARK}
      rehypePlugins={katex}
      preprocess={mathDelimiters}
      className="prose prose-sm prose-zinc max-w-none prose-pre:m-0 prose-pre:bg-transparent prose-pre:p-0 prose-table:text-sm"
      components={{ CodeHeader, SyntaxHighlighter }}
      componentsByLanguage={{ mermaid: { CodeHeader: NoHeader, SyntaxHighlighter: Mermaid } }}
    />
  );
}

// --- math -------------------------------------------------------------------------------------

const MATH = /\$\$[\s\S]+?\$\$|\\\(|\\\[|\$[^\s$][^$\n]*\$/;

function hasMath(text: string): boolean {
  return MATH.test(text);
}

/** `\( … \)` and `\[ … \]`, as models often write them, become `$ … $` and `$$ … $$`. */
function mathDelimiters(text: string): string {
  return text
    .replace(/\\\[([\s\S]+?)\\\]/g, (_, body: string) => `$$${body}$$`)
    .replace(/\\\(([\s\S]+?)\\\)/g, (_, body: string) => `$${body}$`);
}

let katexPlugins: PluggableList | null = null;
let katexLoading: Promise<PluggableList> | null = null;

/** KaTeX loads the first time a message has math. */
function useKatex(needed: boolean): PluggableList {
  const [plugins, setPlugins] = useState<PluggableList>(katexPlugins ?? []);
  useEffect(() => {
    if (!needed || plugins.length) return;
    katexLoading ??= Promise.all([import("rehype-katex"), import("katex/dist/katex.min.css")]).then(([m]) => {
      katexPlugins = [m.default];
      return katexPlugins;
    });
    let live = true;
    katexLoading.then((p) => live && setPlugins(p), () => {});
    return () => {
      live = false;
    };
  }, [needed, plugins.length]);
  return plugins;
}

// --- Mermaid ----------------------------------------------------------------------------------

let mermaidLoading: Promise<typeof import("mermaid").default> | null = null;

function loadMermaid() {
  mermaidLoading ??= import("mermaid").then(({ default: mermaid }) => {
    mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "neutral" });
    return mermaid;
  });
  return mermaidLoading;
}

/** A Mermaid block: drawn once the block is complete (Mermaid loads on first use), with a toggle to
 * the code. Shows the code while it streams or when the diagram does not parse. */
function Mermaid(props: SyntaxHighlighterProps) {
  const { text, status } = useMessagePartText();
  const code = props.code.replace(/\n$/, "");
  const complete = status.type !== "running" || text.includes(`${code}\n\`\`\``);
  const id = `mermaid-${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const [svg, setSvg] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const [showCode, setShowCode] = useState(false);

  useEffect(() => {
    if (!complete) return;
    let live = true;
    loadMermaid()
      .then((mermaid) => mermaid.render(id, code))
      .then(
        (out) => live && setSvg(out.svg),
        () => live && setFailed(true),
      );
    return () => {
      live = false;
    };
  }, [complete, code, id]);

  if (!svg || showCode)
    return (
      <>
        <CodeBar language="mermaid" code={code}>
          {svg && (
            <button className="flex items-center gap-1 hover:text-zinc-900" onClick={() => setShowCode(false)}>
              <Workflow className="size-3.5" /> Diagram
            </button>
          )}
        </CodeBar>
        <SyntaxHighlighter {...props} />
        {failed && <p className="not-prose -mt-2 mb-3 text-xs text-zinc-500">This diagram could not be drawn.</p>}
      </>
    );
  // The diagram sits in the answer as it is; its buttons stay at its top right.
  const btn = "flex items-center gap-1 rounded-md px-1.5 py-0.5 hover:bg-zinc-100 hover:text-zinc-900";
  return (
    <div className="not-prose my-3">
      <div className="flex justify-end gap-1 text-xs text-zinc-500">
        <button className={btn} onClick={() => setShowCode(true)}>
          <Code className="size-3.5" /> Code
        </button>
        <CopyButton code={code} className={btn} />
      </div>
      <div className="flex justify-center overflow-x-auto" dangerouslySetInnerHTML={{ __html: svg }} />
    </div>
  );
}

/** Mermaid blocks draw their own bar: none above the diagram, a code bar in the code view. */
function NoHeader() {
  return null;
}

// --- code -------------------------------------------------------------------------------------

function CodeHeader({ language, code }: CodeHeaderProps) {
  return <CodeBar language={language} code={code ?? ""} />;
}

/** The bar above a code block: its language, then its buttons. */
function CodeBar({ language, code, children }: { language?: string; code: string; children?: ReactNode }) {
  return (
    <div className="not-prose mt-3 flex items-center justify-between rounded-t-lg bg-zinc-100 px-3 py-1.5 text-xs text-zinc-500">
      <span>{language || "text"}</span>
      <div className="flex items-center gap-3">
        {children}
        <CopyButton code={code} className="flex items-center gap-1 hover:text-zinc-900" />
      </div>
    </div>
  );
}

function CopyButton({ code, className }: { code: string; className: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      className={className}
      onClick={async () => {
        await navigator.clipboard.writeText(code);
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      {copied ? "Copied" : "Copy"}
    </button>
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
