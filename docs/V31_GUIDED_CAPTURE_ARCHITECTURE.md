# v31 guided-capture enterprise architecture

This build extends v30 with a **guided manual capture** workflow.

## Why v31 exists

Autonomous crawling is good for page discovery, but it is weak at deciding the **exact intended element** when several controls look similar.

v31 adds a second source of truth:
- the user explores the AUT manually in a headed Playwright browser
- the framework captures the exact clicked or edited element in parallel
- the captured selector is then saved into the correct `pageObjects/<Page>.js|ts` file

This reduces locator hallucination and reduces load on the LLM.

## Core rules that remain intact

- `pageObjects/` = locators only
- `pages/` = methods only
- tests call methods only
- strict reuse of finalized locators and methods
- JavaScript default, TypeScript optional
- exact prompt ownership in existing files
- exact testcase step order preserved

## New commands

### 1. start-guided-capture

Launches a headed Playwright browser and starts a guided capture session.

What happens:
- opens the AUT
- optionally reuses auth state
- injects a lightweight page script that listens to click/change/input events
- for every captured element it stores:
  - URL
  - title
  - route template
  - tag / role / text
  - `outerHTML`
  - CSS
  - XPath

Output:
- `workspace/dom/guided_capture_session.json`

Example:
```bash
python -m enterprise_rag_playwright.cli start-guided-capture --base-url http://10.7.1.8 --workspace workspace
```

### 2. save-captured-locators

Converts the raw capture session into a cleaner capture catalog.

What happens:
- de-duplicates repeated clicks
- keeps the strongest selector candidates from the captured element
- writes a compact catalog file

Output:
- `workspace/dom/guided_capture_catalog.json`

Example:
```bash
python -m enterprise_rag_playwright.cli save-captured-locators --workspace workspace
```

### 3. materialize-pageobjects

Reads the capture catalog and fills the exact locator prompts already written in your existing `pageObjects/*.js|ts` files.

What happens:
- reads comments from each existing pageObject file
- finds the best captured event for that prompt
- writes exactly that locator into that same file
- does **not** add extra locators into existing files

Output:
- updated `pageObjects/*.js|ts`
- `output/generated/catalog_materialization_report.json`

Example:
```bash
python -m enterprise_rag_playwright.cli materialize-pageobjects --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
```

### 4. generate-tests-from-catalog

Runs the normal enterprise flow, but first materializes pageObjects from the guided-capture catalog.

What happens:
1. catalog → pageObjects
2. prepare-framework completes only the owned incomplete page methods
3. generate-tests writes ordered Playwright tests
4. validation/autofix loop runs
5. only passing specs are promoted into `output/generated/tests`

Example:
```bash
python -m enterprise_rag_playwright.cli generate-tests-from-catalog --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

## End-to-end flow in plain language

### Step 1 — index-framework
The framework reads your existing project so it knows what files, methods, and locators already exist.

### Step 2 — start-guided-capture
You manually explore the app in a real browser. The system quietly records what exact element you touched.

### Step 3 — save-captured-locators
The raw capture events are cleaned into a reusable catalog.

### Step 4 — materialize-pageobjects
The system opens your existing `pageObjects/*.js|ts` files and fills only the prompts that belong there.

### Step 5 — prepare-framework
The system completes your existing method skeletons in `pages/*.js|ts` using only the locators from the matching pageObject file.

### Step 6 — generate-tests-from-catalog
The system reads the testcase `.md`, maps the steps in order, writes the spec, validates it, and tries autofix rounds if needed.

## Important files in v31

### `src/enterprise_rag_playwright/dom/guided_capture.py`
Starts the manual capture session and records element interactions.

### `src/enterprise_rag_playwright/dom/capture_catalog.py`
Converts raw capture events into a cleaned catalog.

### `src/enterprise_rag_playwright/generation/catalog_materializer.py`
Matches existing pageObject prompts to captured events and writes the final locator strings into the correct files.

### `src/enterprise_rag_playwright/generation/framework_preparer.py`
Completes only the owned incomplete page methods without cross-file leakage.

### `src/enterprise_rag_playwright/generation/test_generator.py`
Generates the final ordered Playwright spec and runs the staged validation/autofix loop.

## Recommended no-auth execution sequence

```bash
python -m enterprise_rag_playwright.cli index-framework --framework-dir examples/sample_framework --workspace workspace
python -m enterprise_rag_playwright.cli start-guided-capture --base-url http://10.7.1.8 --workspace workspace
python -m enterprise_rag_playwright.cli save-captured-locators --workspace workspace
python -m enterprise_rag_playwright.cli materialize-pageobjects --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli generate-tests-from-catalog --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

## Recommended auth execution sequence

```bash
python -m enterprise_rag_playwright.cli bootstrap-auth --base-url https://your-app.example.com --workspace workspace
python -m enterprise_rag_playwright.cli start-guided-capture --base-url https://your-app.example.com --workspace workspace
python -m enterprise_rag_playwright.cli save-captured-locators --workspace workspace
python -m enterprise_rag_playwright.cli materialize-pageobjects --framework-dir examples/sample_framework --workspace workspace --output-dir output/generated
python -m enterprise_rag_playwright.cli generate-tests-from-catalog --framework-dir examples/sample_framework --testcase-file examples/functional_testcases/login_and_new_button.md --workspace workspace --output-dir output/generated
```

## Low-technical explanation

Think of the system as four people working together:

1. **Librarian** — remembers your existing framework so code can be reused.
2. **Guide** — follows you while you explore the app and notes the exact elements you touched.
3. **Writer** — puts the locators into `pageObjects` and the methods into `pages`.
4. **Tester** — runs the generated Playwright test and tries to fix it if it fails.

That is the v31 model.
