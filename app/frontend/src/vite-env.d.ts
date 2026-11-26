/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Absolute URL of the API when it is not on this page's origin. */
  readonly VITE_API_BASE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
