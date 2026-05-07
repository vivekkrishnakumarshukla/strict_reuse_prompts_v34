# Enterprise Playwright RAG (strict reuse-first framework split)

This repo enforces the following contract end to end:

- `pageObjects/` contains **locators only**
- `pages/` contains **methods/functions only**
- generated tests call **page methods only**
- tests do **not** hardcode locators
- DOM crawling and optional Playwright codegen feed the locator catalog written into `pageObjects/`
- by default, generation is restricted to the existing `pages/` and `pageObjects/` files already present in the framework
- if locator coverage is missing for an existing page, the repo reports it explicitly instead of silently creating extra page files
- after generation, the repo runs a quick **self-heal** pass to catch and repair syntax issues

## Supported flow

1. Index the existing framework
2. Crawl the AUT in Playwright headless mode
3. Optionally guide discovery with seed routes and click plans
4. Materialize locator catalogs into the existing `pageObjects/` files only
5. Complete vibe-coded methods inside the existing `pages/` files only
6. Generate Playwright tests that call those page methods
7. Run self-heal and write coverage / locator audit reports

## Commands

```bash
python -m pip install -r requirements.txt
python -m pip install -e .
playwright install
python -m enterprise_rag_playwright.cli index-framework --framework-dir examples/sample_framework --workspace workspace
python -m enterprise_rag_playwright.cli scan-dom --base-url https://www.saucedemo.com/ --workspace workspace
python -m enterprise_rag_playwright.cli prepare-framework --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli generate-tests --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

## Authenticated crawl

If you need authenticated pages, create storage state first:

```bash
mkdir -p playwright/.auth
npx playwright codegen https://www.saucedemo.com/ --save-storage=playwright/.auth/storageState.json
python -m enterprise_rag_playwright.cli scan-dom --base-url https://www.saucedemo.com/ --storage-state playwright/.auth/storageState.json --workspace workspace
```

Playwright documents `--save-storage` for recording auth state and recommends resilient locators such as role, text, label, and test-id locators.

## Codegen merge

If you walk the app manually with Playwright codegen, merge the recording into the framework with:

```bash
python -m enterprise_rag_playwright.cli merge-codegen \
  --recorded-file path/to/recorded.js \
  --page-file examples/sample_framework/pages/DashboardPage.js \
  --locator-file examples/sample_framework/pageObjects/DashboardPage.js \
  --method-name dashboardWalkthrough
```

This merge flow stores locator definitions in `pageObjects/` and adds executable methods to `pages/`.

## Self-heal

Run a post-generation repair pass at any time:

```bash
python -m enterprise_rag_playwright.cli self-heal --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
```

## Output expectations

- `examples/sample_framework/pageObjects/*.js` -> locator catalogs only
- `examples/sample_framework/pages/*.js` -> executable page methods only
- `output/generated/tests/*.spec.js` -> generated tests that import from `pages/`
- `output/generated/self_heal_report.json` -> syntax/self-heal results
- `output/generated/locator_coverage_audit.json` -> pages with missing locator coverage
- `workspace/dom/locator_report.*` -> route + locator inventory

## Provider switch

The repo keeps OpenAI and Azure OpenAI switchable through the same Python client pattern, using Azure `base_url` / deployment settings when Azure mode is enabled. Microsoft documents this endpoint-switching approach, and Azure OpenAI is supported by the modern OpenAI Python library.


## Playwright TypeScript

This package includes a Playwright TypeScript sample framework. Generated tests can target `.ts` files, with `pageObjects/` holding locators and `pages/` holding methods.


## Dual-language framework output

Set `PROGRAMMING_LANGUAGE` in `.env` or your shell:

```env
PROGRAMMING_LANGUAGE=javascript
```

or

```env
PROGRAMMING_LANGUAGE=typescript
```

Behavior:
- `auto` = infer from the existing framework files/configs
- `javascript` = create new framework files as `.js`
- `typescript` = create new framework files as `.ts`

The generator preserves the strict split in both languages:
- `pageObjects/` = locators only
- `pages/` = methods only
- tests call page methods only

For a brand-new framework, bootstrap it first:

```bash
python -m enterprise_rag_playwright.cli bootstrap-framework --framework-dir examples/sample_framework_js
```

Then run the normal flow:

```bash
python -m enterprise_rag_playwright.cli index-framework --framework-dir examples/sample_framework_js --workspace workspace
python -m enterprise_rag_playwright.cli scan-dom --base-url https://www.saucedemo.com/ --workspace workspace
python -m enterprise_rag_playwright.cli prepare-framework --framework-dir examples/sample_framework_js --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli generate-tests --framework-dir examples/sample_framework_js --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

## Enterprise runtime autofix loop

This repo now includes a Playwright-driven autofix loop for generated tests.

Flow:
1. Generate or stage a Playwright spec.
2. Run it headlessly with Playwright Test.
3. Capture the real runtime failure.
4. Analyze the failure category.
5. Patch the relevant `pageObjects/`, `pages/`, or staged spec file.
6. Re-run until it passes or the configured retry budget is exhausted.
7. Only passed specs are promoted into `output/generated/tests/`.

Useful settings in `.env`:
- `PROGRAMMING_LANGUAGE=javascript|typescript`
- `MAX_VALIDATION_REPAIR_ROUNDS=5`
- `VALIDATION_TIMEOUT_SECONDS=180`
- `RUNTIME_AUTOFIX_BUDGET=6`

Useful commands:
```bash
python -m enterprise_rag_playwright.cli generate-tests --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli validate-generated --framework-dir examples/sample_framework --spec-file output/generated/failed_tests/login_and_new_button.spec.js --workspace workspace --output-dir output/generated
```


## Protected applications with login

Set the AUTH_* values in `.env` and the crawler can log in automatically in headless mode, save Playwright storage state, and then crawl protected pages.

Typical flow:

```bash
python -m enterprise_rag_playwright.cli bootstrap-auth --base-url https://your-app.example.com
python -m enterprise_rag_playwright.cli scan-dom --base-url https://your-app.example.com --workspace workspace
```

If `AUTH_ENABLED=true` and `AUTH_BOOTSTRAP_ON_SCAN=true`, `scan-dom` will bootstrap auth automatically when no `--storage-state` is provided.


## v16 framework-first validation path

In v16 the generator stages candidate specs directly inside the real framework `tests/` folder using a temporary `*.candidate.spec.js|ts` name. That keeps all relative imports to `pages/`, `pageObjects/`, and `testFixtures/` correct during headless Playwright validation. Only after the candidate passes is it promoted to the final framework `tests/` file and copied into `output/generated/tests/`. Failing candidates are moved to `output/generated/failed_tests/` with the validation report.


## No-auth local applications

For apps like `http://10.7.1.8/` that open directly to the dashboard and do **not** require login, keep auth disabled:

```env
AUTH_ENABLED=false
AUTH_BOOTSTRAP_ON_SCAN=false
AUTH_LOGIN_URL=
AUTH_USERNAME=
AUTH_PASSWORD=
AUTH_USERNAME_SELECTOR=
AUTH_PASSWORD_SELECTOR=
AUTH_SUBMIT_SELECTOR=
AUTH_SUCCESS_SELECTOR=
AUTH_SUCCESS_URL_CONTAINS=
```

Then seed important routes through `.env` or a seed file:

```env
CRAWL_SEED_URLS=/submission,/submissions/new
CRAWL_DYNAMIC_ROUTE_HINTS=submission,new,review,cart,checkout
```

## Dynamic routes like /44, /45, /46

The crawler now normalizes numeric or UUID-like URL segments into a route template such as `http://10.7.1.8/:id`. That lets the system treat `/44`, `/45`, and `/46` as the same dynamic page family while still keeping the real discovered URLs in the DOM inventory.

The crawler also clicks navigation-like controls such as Review, Continue, Next, Cart, and Checkout to expose deeper pages that are not plain links.

## Locator mode

This package stores **CSS selectors first** and **XPath selectors second** in `pageObjects/`.
During DOM scan, the crawler captures `outerHTML`, computes strong CSS/XPath candidates from live attributes such as `id`, `data-test`, `data-testid`, and `name`, and then writes validated selector chains into the locator catalogs.

For best results in your AUT, add stable `id`, `name`, `data-test`, or `data-testid` attributes to interactive controls.


## Exact XPath extraction

This build prefers **devtools-like XPath** extraction during `scan-dom`. The scanner first tries unique attribute XPath such as `//*[@id="..."]`, `//*[@data-test="..."]`, `//*[@name="..."]`, `//a[@href="..."]`, and falls back to an absolute XPath only when a unique attribute XPath is not available. Locator files store plain selector strings such as `xpath=//*[@id="login-button"]`.


## Autonomous crawler agent

`scan-dom` now does two passes:
1. a same-origin breadth crawl
2. an autonomous Playwright exploration pass that clicks navigation-like controls and records the selector used for each transition in `workspace/dom/agent_capture_report.json`.

This keeps strict reuse intact while improving post-login and button-driven page discovery.

## v31 guided capture workflow

This build adds a manual guided-capture path when pure crawl is not enough for exact locators.

Commands:

```bash
python -m enterprise_rag_playwright.cli start-guided-capture --base-url http://10.7.1.8 --workspace workspace
python -m enterprise_rag_playwright.cli save-captured-locators --workspace workspace
python -m enterprise_rag_playwright.cli materialize-pageobjects --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli generate-tests-from-catalog --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

See `docs/V31_GUIDED_CAPTURE_ARCHITECTURE.md` for the full file-by-file explanation and end-to-end flow.
