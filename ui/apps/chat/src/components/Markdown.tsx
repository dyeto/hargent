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
      componentsByLanguage={{ mermaid: { SyntaxHighlighter: Mermaid } }}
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
      <div className="relative">
        {svg && <Toggle label="Diagram" icon={<Workflow className="size-3.5" />} onClick={() => setShowCode(false)} />}
        <SyntaxHighlighter {...props} />
        {failed && <p className="not-prose -mt-2 mb-3 text-xs text-zinc-500">This diagram could not be drawn.</p>}
      </div>
    );
  return (
    <div className="not-prose relative mb-3 rounded-b-lg border border-t-0 border-zinc-100 bg-white p-3">
      <Toggle label="Code" icon={<Code className="size-3.5" />} onClick={() => setShowCode(true)} />
      <div className="flex justify-center overflow-x-auto" dangerouslySetInnerHTML={{ __html: svg }} />
    </div>
  );
}

function Toggle(props: { label: string; icon: ReactNode; onClick: () => void }) {
  return (
    <button
      className="absolute top-2 right-2 z-10 flex items-center gap-1 rounded-md border border-zinc-200 bg-white px-2 py-0.5 text-xs text-zinc-600 hover:text-zinc-900"
      onClick={props.onClick}
    >
      {props.icon}
      {props.label}
    </button>
  );
}

// --- code -------------------------------------------------------------------------------------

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
