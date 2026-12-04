// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const SRC_ROOT = resolve(import.meta.dirname, "..");

const PURE_NAVIGATION_MODULES = [
  "geometry.ts",
  "preflight.ts",
  "remaining.ts",
  "clock.ts",
  "source.ts",
  "simulator.ts",
  "matcher.ts",
  "alerts.ts",
  "deviation.ts",
  "guidance.ts",
  "thresholds.ts",
] as const;

const FORBIDDEN_IMPORT_PREFIXES = [
  "react",
  "maplibre-gl",
  "../api/",
  "../components/",
  "../state/",
] as const;

const FORBIDDEN_GLOBALS = [
  "window",
  "document",
  "fetch",
  "localStorage",
  "sessionStorage",
] as const;

const FORBIDDEN_UPSTREAM_TOKENS = [
  "api.geoapify.com",
  "api.open-meteo.com",
  "routed-foot",
  "routed-bike",
  "routed-car",
  "GEOAPIFY_API_KEY",
  "backend/data",
] as const;

/** Strip line and block comments while keeping string/template literals intact. */
function stripComments(source: string): string {
  return source.replace(
    /"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\/\*[\s\S]*?\*\/|\/\/[^\n]*/g,
    (token) =>
      token.startsWith("//") || token.startsWith("/*")
        ? token.replace(/[^\n]/g, " ")
        : token,
  );
}

function extractImportSpecifiers(code: string): string[] {
  const specifiers: string[] = [];
  const staticImport =
    /(?:^|[;\n])\s*(?:import|export)\s+(?:type\s+)?(?:[\s\S]*?\s+from\s+)?["']([^"']+)["']/g;
  const dynamicImport = /\bimport\s*\(\s*["']([^"']+)["']\s*\)/g;
  for (const regex of [staticImport, dynamicImport]) {
    for (const match of code.matchAll(regex)) {
      specifiers.push(match[1]);
    }
  }
  return specifiers;
}

function isForbiddenImport(specifier: string): boolean {
  return FORBIDDEN_IMPORT_PREFIXES.some((prefix) =>
    prefix.endsWith("/")
      ? specifier.startsWith(prefix) || specifier === prefix.slice(0, -1)
      : specifier === prefix || specifier.startsWith(`${prefix}/`),
  );
}

const SOURCE_EXTENSIONS = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".json"]);

function listNonTestSourceFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    const rel = relative(SRC_ROOT, full).replaceAll("\\", "/");
    if (entry.isDirectory()) {
      if (rel === "test") continue;
      files.push(...listNonTestSourceFiles(full));
    } else if (
      SOURCE_EXTENSIONS.has(extname(entry.name)) &&
      !/\.test\.[^.]+$/.test(entry.name) &&
      entry.name !== "test-utils.ts"
    ) {
      files.push(full);
    }
  }
  return files.sort();
}

describe("frontend architecture boundaries", () => {
  it("keeps pure navigation modules free of UI/API/state imports and browser globals", () => {
    const violations: string[] = [];
    const globalPattern = new RegExp(`\\b(${FORBIDDEN_GLOBALS.join("|")})\\b`, "g");

    for (const fileName of PURE_NAVIGATION_MODULES) {
      const fullPath = join(SRC_ROOT, "navigation", fileName);
      const raw = readFileSync(fullPath, "utf8");
      const code = stripComments(raw);

      for (const specifier of extractImportSpecifiers(code)) {
        if (isForbiddenImport(specifier)) {
          violations.push(`navigation/${fileName}: forbidden import "${specifier}"`);
        }
      }

      for (const match of code.matchAll(globalPattern)) {
        violations.push(`navigation/${fileName}: forbidden global "${match[1]}"`);
      }
    }

    expect(violations).toEqual([]);
  });

  it("embeds no forbidden upstream API URLs or secrets in non-test frontend source files", () => {
    const files = listNonTestSourceFiles(SRC_ROOT);
    expect(files.length).toBeGreaterThan(0);

    const violations: string[] = [];
    for (const fullPath of files) {
      const content = readFileSync(fullPath, "utf8");
      const rel = relative(SRC_ROOT, fullPath).replaceAll("\\", "/");
      for (const token of FORBIDDEN_UPSTREAM_TOKENS) {
        if (content.includes(token)) {
          violations.push(`${rel}: contains forbidden token "${token}"`);
        }
      }
    }

    expect(violations).toEqual([]);
  });
});
