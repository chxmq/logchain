import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";
import { resetClient } from "../api";
import { resetStore } from "../store";

afterEach(() => {
  cleanup();
  resetStore();
  resetClient();
  window.localStorage.clear();
  window.sessionStorage.clear();
});
