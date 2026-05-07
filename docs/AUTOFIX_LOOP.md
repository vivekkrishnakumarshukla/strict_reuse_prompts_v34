# Runtime autofix loop

The runtime autofix loop uses Playwright failure evidence to patch only the files that matter.

## Signals used
- Playwright stdout/stderr
- imported runtime files from the staged spec
- stack traces and failing line numbers
- live DOM inventory from `workspace/dom/dom_inventory.json`
- paired page/pageObject context

## Repair order
1. Deterministic normalization of page/pageObject files
2. Failure analysis and category classification
3. Locator healing in `pageObjects/`
4. Method healing in `pages/`
5. Spec healing if needed
6. Re-run Playwright headlessly

## Promotion gate
A spec is promoted into `output/generated/tests/` only after a successful validation run.
Failed attempts remain in `output/generated/failed_tests/`.
