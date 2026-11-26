/** Text preparation for model-written Markdown; see SafeMarkdown. */

// A line holding nothing but a tag: <problem_analysis>, </recommended_steps>.
const TAG_LINE = /^[ \t]*<(\/?)([A-Za-z][\w-]{0,40})>[ \t]*$/;
const FENCE = /^[ \t]{0,3}(`{3,}|~{3,})/;
// Only these can open HTML in Markdown: <tag, </tag, <!-- , <?, <!DOCTYPE.
const HTML_START = /<(?=[A-Za-z/!?])/g;

function escapeOutsideCode(line: string): string {
  // Even segments are prose, odd ones are inside `inline code`, where an
  // entity would be shown literally instead of decoded.
  return line
    .split(/(`+[^`]*`+)/)
    .map((segment, index) => (index % 2 === 1 ? segment : segment.replace(HTML_START, "&lt;")))
    .join("");
}

/**
 * Models often echo the prompt's tag style and answer in pseudo-XML.  To a
 * Markdown parser those tags open HTML blocks, and dropping HTML (which we
 * must) would also drop the paragraph that follows each tag.  So, outside
 * code: a tag alone on a line becomes a heading (or nothing, when it
 * closes), and any other "<" that could start HTML is escaped so the text is
 * shown exactly as written.  Code blocks are left untouched.
 */
export function prepare(text: string): string {
  const out: string[] = [];
  let fence: string | null = null;
  for (const line of text.split("\n")) {
    const marker = FENCE.exec(line)?.[1];
    if (fence) {
      if (marker && marker[0] === fence[0] && marker.length >= fence.length) fence = null;
      out.push(line);
      continue;
    }
    if (marker) {
      fence = marker;
      out.push(line);
      continue;
    }
    const tag = TAG_LINE.exec(line);
    if (tag) {
      if (!tag[1]) {
        const title = (tag[2] ?? "").replace(/[_-]+/g, " ").trim();
        out.push("", `#### ${title.charAt(0).toUpperCase()}${title.slice(1)}`, "");
      }
      continue;
    }
    out.push(escapeOutsideCode(line));
  }
  return out.join("\n");
}
