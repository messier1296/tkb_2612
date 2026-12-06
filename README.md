# AcciLess Navi (`tkb_2612`)

Rust Axum backend (`backend/`), React/TypeScript/MapLibre frontend (`frontend/`), OpenAPI contract (`docs/api/openapi.yaml`), Firestore rules (`deploy/firestore.rules`), and container build (`Dockerfile`).

## Verification
```bash
python3 -B backend/scripts/extract_route_examples.py --check
python3 -B scripts/check_invariants.py
cargo fmt --manifest-path backend/Cargo.toml --check
cargo clippy --manifest-path backend/Cargo.toml --all-targets --locked -- -D warnings
cargo test --manifest-path backend/Cargo.toml --locked
(cd frontend && npm run generate:api && git diff --exit-code -- src/api/generated && npm run typecheck && npm test && npm run build)
```
