/**
 * Checks made in the browser before anything is uploaded.  The server
 * enforces all of these again; doing them here just saves a round trip and
 * gives a specific message.
 */
import type { Limits } from "../api";
import { formatBytes } from "./format";

export function validateLogFile(file: File, limits: Limits): string | null {
  if (file.size === 0) return `"${file.name}" is empty.`;
  if (file.size > limits.max_upload_bytes) {
    return `"${file.name}" is ${formatBytes(file.size)}; the limit is ${formatBytes(limits.max_upload_bytes)}.`;
  }
  return null;
}

export function validateLogText(text: string, limits: Limits): string | null {
  if (!text.trim()) return "Paste some log text first.";
  const bytes = new Blob([text]).size;
  if (bytes > limits.max_upload_bytes) {
    return `The pasted text is ${formatBytes(bytes)}; the limit is ${formatBytes(limits.max_upload_bytes)}.`;
  }
  return null;
}

export function validateDocs(files: File[], limits: Limits): string | null {
  if (files.length === 0) return "Choose at least one documentation file.";
  if (files.length > limits.max_doc_files) {
    return `${files.length} files selected; at most ${limits.max_doc_files} can be uploaded at once.`;
  }
  const allowed = limits.doc_extensions.map((extension) => extension.toLowerCase());
  for (const file of files) {
    const name = file.name.toLowerCase();
    if (!allowed.some((extension) => name.endsWith(extension))) {
      return `"${file.name}" is not a supported type (${allowed.join(", ")}).`;
    }
    if (file.size > limits.max_doc_bytes) {
      return `"${file.name}" is ${formatBytes(file.size)}; the per-file limit is ${formatBytes(limits.max_doc_bytes)}.`;
    }
  }
  const total = files.reduce((sum, file) => sum + file.size, 0);
  if (total > limits.max_docs_request_bytes) {
    return `These files total ${formatBytes(total)}; one upload may carry ${formatBytes(limits.max_docs_request_bytes)}.`;
  }
  return null;
}

/** A pasted log travels as a file, so it gets the file size limit rather
 * than the much smaller limit servers apply to plain form fields. */
export function textToFile(text: string): File {
  return new File([text], "pasted-log.txt", { type: "text/plain" });
}
