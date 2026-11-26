import Markdown from "react-markdown";
import type { Components } from "react-markdown";
import { prepare } from "../lib/markdown";

/**
 * Renders model-written Markdown without letting it reach outside the page.
 *
 * Remediation text is produced by a language model from log lines and
 * documents, both of which can carry text an outsider chose.  So:
 *
 * - images are never rendered: an image URL is fetched without a click, and
 *   whatever is in the URL goes to whoever controls the host;
 * - links are shown with their address but are not clickable;
 * - no HTML is ever interpreted.
 *
 * This module is loaded on demand: only the resolution view needs the
 * Markdown parser.
 */
const components: Components = {
  a({ children, href }) {
    return (
      <span className="inert-link">
        {children}
        {href ? ` (${href})` : ""}
      </span>
    );
  },
  img({ alt }) {
    return <span className="inert-link">[image not shown{alt ? `: ${alt}` : ""}]</span>;
  },
};

export default function SafeMarkdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <Markdown skipHtml components={components}>
        {prepare(text)}
      </Markdown>
    </div>
  );
}
