//! モジュール間の依存方向を検査する（README.mdの依存方向）。
//!
//! ソース中のパス（`name::`）を探す簡易検査で、コメント行と、ファイル末尾の
//! `#[cfg(test)]` 以降（単体テスト）は除く。単体テストではスタブ（`testing`）や
//! `#[tokio::test]` を使ってよい。
//! `use crate::{api, ...}` のように末尾が `::` でない書き方は検出できないので、
//! 他モジュールは `name::item` の形で参照する。

use std::fs;
use std::path::{Path, PathBuf};
use syn::punctuated::Punctuated;
use syn::visit::Visit;
use syn::{AttrStyle, Attribute, Expr, ExprLit, Lit, Meta, Token};

fn rust_files_under(dir: &Path) -> Vec<PathBuf> {
    let mut files = Vec::new();
    for entry in fs::read_dir(dir).unwrap() {
        let path = entry.unwrap().path();
        if path.is_dir() {
            files.extend(rust_files_under(&path));
        } else if path.extension().is_some_and(|e| e == "rs") {
            files.push(path);
        }
    }
    files.sort();
    files
}

/// `src/<module>` 以下の.rsファイル（`src/<module>.rs` の単一ファイルも含む）。
/// まだ無いモジュール（②の `src/bin/` 等）は空。
fn rust_files(module: &str) -> Vec<PathBuf> {
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    let mut files = Vec::new();
    let dir = src.join(module);
    if dir.is_dir() {
        files = rust_files_under(&dir);
    }
    let single = src.join(format!("{module}.rs"));
    if single.is_file() {
        files.push(single);
    }
    files
}

fn is_ident_char(c: char) -> bool {
    c.is_alphanumeric() || c == '_'
}

/// `code` に識別子 `name` に続く `::` があれば、その直後の文字列を返す。
fn path_uses<'a>(code: &'a str, name: &str) -> Vec<&'a str> {
    let needle = format!("{name}::");
    code.match_indices(&needle)
        .filter(|(i, _)| !code[..*i].chars().next_back().is_some_and(is_ident_char))
        .map(|(i, _)| &code[i + needle.len()..])
        .collect()
}

/// コード行を (ファイル, 行番号, 内容) で列挙する。
fn code_lines(module: &str) -> Vec<(PathBuf, usize, String)> {
    rust_files(module)
        .into_iter()
        .flat_map(|file| {
            let source = fs::read_to_string(&file).unwrap();
            source
                .lines()
                .enumerate()
                .take_while(|(_, line)| line.trim() != "#[cfg(test)]")
                .filter(|(_, line)| !line.trim_start().starts_with("//"))
                .map(|(n, line)| (file.clone(), n + 1, line.to_owned()))
                .collect::<Vec<_>>()
        })
        .collect()
}

fn assert_no_dependency(module: &str, forbidden: &[&str]) {
    for (file, line, code) in code_lines(module) {
        for name in forbidden {
            assert!(
                path_uses(&code, name).is_empty(),
                "{}:{line}: {module} は {name} に依存してはいけません",
                file.display()
            );
        }
    }
}

const RUNTIME_AND_HTTP: [&str; 4] = ["tokio", "axum", "reqwest", "hyper"];

#[test]
fn path_detection_respects_identifier_boundaries() {
    assert_eq!(
        path_uses("use crate::data::load_engine;", "data"),
        ["load_engine;"]
    );
    assert!(path_uses("let m = metadata::read();", "data").is_empty());
    assert_eq!(path_uses("tokio::spawn(x)", "tokio"), ["spawn(x)"]);
}

#[test]
fn contract_depends_on_no_implementation() {
    let mut forbidden = vec!["domain", "data", "api", "providers", "testing"];
    forbidden.extend(RUNTIME_AND_HTTP);
    assert_no_dependency("contract", &forbidden);
}

/// ③の起動・設定・ログの部品（`api` と同じく、エンジン側へは契約と `data` の入口だけで触れる）。
const SERVER_SIDE: [&str; 4] = ["config", "startup", "logging", "main"];

#[test]
fn engine_side_does_not_depend_on_api_side() {
    let mut forbidden = vec![
        "api",
        "providers",
        "testing",
        "config",
        "startup",
        "logging",
    ];
    forbidden.extend(RUNTIME_AND_HTTP);
    assert_no_dependency("domain", &forbidden);
    assert_no_dependency("data", &forbidden);
    // ②の前処理コマンド（`src/bin/`）も同じ規則（共通前提2章）
    assert_no_dependency("bin", &forbidden);
}

#[test]
fn providers_depend_only_on_contract() {
    assert_no_dependency(
        "providers",
        &[
            "domain", "data", "api", "testing", "config", "startup", "logging",
        ],
    );
}

#[test]
fn server_side_uses_engine_only_through_contract_and_data_entry_points() {
    for module in SERVER_SIDE {
        assert!(!rust_files(module).is_empty(), "src/{module}.rs がない");
        assert_no_dependency(module, &["domain", "testing"]);
        assert_data_entry_points_only(module);
    }
}

/// `use crate::{a, b}` のまとめ書きは検査をすり抜けるので使わない。
#[test]
fn grouped_crate_imports_are_not_used() {
    for module in [
        "contract",
        "domain",
        "data",
        "api",
        "providers",
        "testing",
        "bin",
        "config",
        "startup",
        "logging",
        "main",
        "lib",
    ] {
        for (file, line, code) in code_lines(module) {
            let compact: String = code.chars().filter(|c| !c.is_whitespace()).collect();
            assert!(
                !compact.contains("crate::{") && !compact.contains("super::{"),
                "{}:{line}: crate::name::item の形で参照してください",
                file.display()
            );
        }
    }
}

#[test]
fn api_uses_engine_only_through_contract_and_data_entry_points() {
    assert_no_dependency("api", &["domain", "testing"]);
    assert_data_entry_points_only("api");
}

fn assert_data_entry_points_only(module: &str) {
    let allowed = ["load_calendar", "load_engine", "LoadError"];
    for (file, line, code) in code_lines(module) {
        for rest in path_uses(&code, "data") {
            assert!(
                allowed.iter().any(|name| rest.starts_with(name)),
                "{}:{line}: {module}から使えるdataは {allowed:?} だけです",
                file.display()
            );
        }
    }
}

fn all_src_rust_files() -> Vec<PathBuf> {
    let src = Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
    rust_files_under(&src)
}

#[test]
fn domain_does_not_depend_on_data() {
    assert_no_dependency("domain", &["data"]);
}

#[test]
fn no_mmap_used() {
    let manifest = Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml");
    let cargo_toml = fs::read_to_string(&manifest).unwrap();
    for (n, line) in cargo_toml.lines().enumerate() {
        let code = line.split('#').next().unwrap_or("");
        assert!(
            !code.contains("memmap"),
            "{}:{}: Cargo.toml は memmap/memmap2 に依存してはいけません",
            manifest.display(),
            n + 1
        );
    }
    for file in all_src_rust_files() {
        let source = fs::read_to_string(&file).unwrap();
        for (n, line) in source
            .lines()
            .enumerate()
            .take_while(|(_, line)| line.trim() != "#[cfg(test)]")
            .filter(|(_, line)| !line.trim_start().starts_with("//"))
        {
            let code = line.split("//").next().unwrap_or("");
            assert!(
                !code.contains("memmap") && !code.contains("libc::mmap"),
                "{}:{}: mmap（memmap / libc::mmap）を使ってはいけません",
                file.display(),
                n + 1
            );
        }
    }
}

fn check_rust_attributes(files: Vec<PathBuf>, check: impl Fn(&Attribute) -> Option<String>) {
    struct AttributeCheck<'a, F> {
        check: &'a F,
        violations: Vec<String>,
    }

    impl<'ast, F: Fn(&Attribute) -> Option<String>> Visit<'ast> for AttributeCheck<'_, F> {
        fn visit_attribute(&mut self, attr: &'ast Attribute) {
            if let Some(violation) = (self.check)(attr) {
                self.violations.push(violation);
            }
        }
    }

    let mut violations = Vec::new();
    for file in files {
        let source = fs::read_to_string(&file).unwrap();
        let syntax =
            syn::parse_file(&source).unwrap_or_else(|error| panic!("{}: {error}", file.display()));
        let mut visitor = AttributeCheck {
            check: &check,
            violations: Vec::new(),
        };
        visitor.visit_file(&syntax);
        for violation in visitor.violations {
            violations.push(format!("{}: {violation}", file.display()));
        }
    }
    assert!(violations.is_empty(), "\n{}", violations.join("\n"));
}

#[test]
fn no_broad_module_level_lint_suppressions() {
    check_rust_attributes(all_src_rust_files(), |attr| {
        if !matches!(attr.style, AttrStyle::Inner(_)) || !attr.path().is_ident("allow") {
            return None;
        }
        let lints = attr
            .parse_args_with(Punctuated::<Meta, Token![,]>::parse_terminated)
            .expect("valid allow attribute");
        let forbidden = lints
            .iter()
            .filter_map(|lint| match lint {
                Meta::Path(path) => Some(
                    path.segments
                        .iter()
                        .map(|segment| segment.ident.to_string())
                        .collect::<Vec<_>>()
                        .join("::"),
                ),
                _ => None,
            })
            .filter(|lint| {
                matches!(
                    lint.as_str(),
                    "unused_variables"
                        | "unused"
                        | "dead_code"
                        | "warnings"
                        | "clippy::all"
                        | "clippy::pedantic"
                )
            })
            .collect::<Vec<_>>();
        (!forbidden.is_empty()).then(|| {
            format!(
                "Remove broad module-level #![allow({})] and address the lints at their source",
                forbidden.join(", ")
            )
        })
    });
}

#[test]
fn ignored_tests_require_a_reason() {
    let tests = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests");
    let mut files = all_src_rust_files();
    files.extend(rust_files_under(&tests));
    check_rust_attributes(files, |attr| {
        if !attr.path().is_ident("ignore") {
            return None;
        }
        let has_reason = matches!(
            &attr.meta,
            Meta::NameValue(value)
                if matches!(&value.value, Expr::Lit(ExprLit { lit: Lit::Str(reason), .. })
                    if !reason.value().trim().is_empty())
        );
        (!has_reason).then(|| "Explain why the test is ignored with #[ignore = \"reason\"]".into())
    });
}
