// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const SRC_ROOT = resolve(import.meta.dirname, "..");

/** Browser/platform adapters allowed to touch browser APIs or orchestrate them. All other non-test files under navigation/ MUST stay pure. */
const NAVIGATION_ADAPTER_FILES = new Set([
  "device.ts",
  "speech.ts",
  "wakeLock.ts",
  "session.ts",
]);

const FORBIDDEN_IMPORT_PREFIXES = [
  "react",
  "maplibre-gl",
  "../api/",
  "../components/",
  "../state/",
  "./device",
  "./speech",
  "./wakeLock",
  "./session",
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

/** Product safety, statistical-framing, passive-UX, and canonical-terminology prohibitions (replaces prose copy rules). */
const FORBIDDEN_UI_COPY_TOKENS = [
  "安全を保証します",
  "事故確率",
  "事故が減る",
  "中間案",
  "事故考慮経路",
  "回避して",
  "避けてください",
  "停止したため安全",
] as const;

const ROUTE_AND_NAV_FORBIDDEN_TOKENS = ["おすすめ"] as const;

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

function listSourceFiles(dir: string): string[] {
  const files: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...listSourceFiles(full));
    } else if (SOURCE_EXTENSIONS.has(extname(entry.name))) {
      files.push(full);
    }
  }
  return files.sort();
}

function sourcePath(file: string): string {
  return relative(SRC_ROOT, file).replaceAll("\\", "/");
}

function listNonTestSourceFiles(dir: string): string[] {
  return listSourceFiles(dir).filter((file) => {
    const rel = sourcePath(file);
    return !rel.startsWith("test/") && !/\.test\.[^.]+$/.test(rel) &&
      rel.split("/").at(-1) !== "test-utils.ts";
  });
}

function listNonGeneratedTypeScriptFiles(): string[] {
  return listNonTestSourceFiles(SRC_ROOT).filter(
    (file) => /\.tsx?$/.test(file) && !sourcePath(file).startsWith("api/generated/"),
  );
}

function checkTypeScriptFiles(
  files: string[],
  check: (source: ts.SourceFile, report: (offset: number, message: string) => void) => void,
): void {
  const violations: string[] = [];
  for (const file of files) {
    const rel = sourcePath(file);
    const source = ts.createSourceFile(rel, readFileSync(file, "utf8"), ts.ScriptTarget.Latest);
    check(source, (offset, message) => {
      const { line, character } = source.getLineAndCharacterOfPosition(offset);
      violations.push(`${rel}:${line + 1}:${character + 1}: ${message}`);
    });
  }
  expect(violations).toEqual([]);
}

function listPureNavigationFiles(): string[] {
  const navDir = join(SRC_ROOT, "navigation");
  return readdirSync(navDir, { withFileTypes: true })
    .filter(
      (entry) =>
        entry.isFile() &&
        entry.name.endsWith(".ts") &&
        !/\.test\.ts$/.test(entry.name) &&
        !NAVIGATION_ADAPTER_FILES.has(entry.name),
    )
    .map((entry) => entry.name)
    .sort();
}

describe("frontend architecture boundaries", () => {
  it("forbids TypeScript and lint escape hatches in handwritten source", () => {
    checkTypeScriptFiles(listNonGeneratedTypeScriptFiles(), (source, report) => {
      for (const match of source.text.matchAll(/@ts-(?:ignore|nocheck|expect-error)\b|\beslint-disable\b/g)) {
        report(match.index, `remove ${match[0]} and fix the underlying diagnostic`);
      }

      function visit(node: ts.Node): void {
        if (node.kind === ts.SyntaxKind.AnyKeyword) {
          report(node.getStart(source), "replace explicit any with a specific type or narrow unknown");
        }
        ts.forEachChild(node, visit);
      }
      visit(source);
    });
  });

  it("forbids skipped and focused tests", () => {
    const tests = listSourceFiles(SRC_ROOT).filter((file) => /\.test\.tsx?$/.test(file));
    const forbiddenFunctions = new Set(["xit", "xdescribe", "fit", "fdescribe"]);
    const forbiddenMethods = new Set(["only", "skip"]);
    checkTypeScriptFiles(tests, (source, report) => {
      function visit(node: ts.Node): void {
        if (ts.isCallExpression(node)) {
          const callee = node.expression;
          if (
            (ts.isIdentifier(callee) && forbiddenFunctions.has(callee.text)) ||
            (ts.isPropertyAccessExpression(callee) && forbiddenMethods.has(callee.name.text))
          ) {
            report(callee.getStart(source), `run this test normally by replacing ${callee.getText(source)}`);
          }
        }
        ts.forEachChild(node, visit);
      }
      visit(source);
    });
  });

  it("keeps ALL non-adapter navigation modules free of UI/API/state/session/adapter imports and browser globals", () => {
    const pureFiles = listPureNavigationFiles();
    expect(pureFiles.length).toBeGreaterThanOrEqual(11);

    const violations: string[] = [];
    const globalPattern = new RegExp(`\\b(${FORBIDDEN_GLOBALS.join("|")})\\b`, "g");

    for (const fileName of pureFiles) {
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

  it("enforces canonical route labels, reference disclaimer, and forbids safety-guarantee or directive UX copy", () => {
    const callouts = readFileSync(join(SRC_ROOT, "components", "RouteCallouts.tsx"), "utf8");
    expect(callouts).toContain('FASTEST_LABEL = "最短時間"');
    expect(callouts).toContain('MIDDLE_LABEL = "バランス"');
    expect(callouts).toContain('SAFE_LABEL = "安全重視"');

    const notes = readFileSync(join(SRC_ROOT, "components", "RouteResultNotes.tsx"), "utf8");
    expect(notes).toContain("過去の事故に基づく参考指標です。事故に遭う確率や安全性を保証するものではありません。");

    const navPanel = readFileSync(join(SRC_ROOT, "components", "NavigationPanel.tsx"), "utf8");
    expect(navPanel).toContain("過去事故の参考情報です。現在の危険や安全を保証するものではありません");

    const violations: string[] = [];
    for (const fullPath of listNonGeneratedTypeScriptFiles()) {
      const code = stripComments(readFileSync(fullPath, "utf8"))
        .replaceAll("事故確率ではなく", "")
        .replaceAll("事故確率ではありません", "");
      const rel = relative(SRC_ROOT, fullPath).replaceAll("\\", "/");
      for (const token of FORBIDDEN_UI_COPY_TOKENS) {
        if (code.includes(token)) {
          violations.push(`${rel}: contains forbidden UI copy token "${token}"`);
        }
      }
      if (
        rel.startsWith("navigation/") ||
        rel.startsWith("components/Route") ||
        rel.startsWith("components/Navigation")
      ) {
        for (const token of ROUTE_AND_NAV_FORBIDDEN_TOKENS) {
          if (code.includes(token)) {
            violations.push(`${rel}: contains forbidden route/nav copy token "${token}"`);
          }
        }
      }
    }

    expect(violations).toEqual([]);
  });
});
