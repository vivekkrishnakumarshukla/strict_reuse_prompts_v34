# Commands

## Index framework
```bash
python -m enterprise_rag_playwright.cli index-framework   --framework-dir examples/sample_framework   --workspace workspace
```

## Scan DOM
```bash
python -m enterprise_rag_playwright.cli scan-dom   --base-url https://www.saucedemo.com/   --workspace workspace
```

## Generate tests
```bash
python -m enterprise_rag_playwright.cli generate-tests   --framework-dir examples/sample_framework   --testcase-file examples/functional_testcases/login_and_new_button.md   --workspace workspace   --output-dir output/generated
```


## bootstrap-framework

Create a starter Playwright framework using `PROGRAMMING_LANGUAGE=javascript|typescript|auto`.

```bash
python -m enterprise_rag_playwright.cli bootstrap-framework --framework-dir examples/sample_framework_js
```


## bootstrap-auth

Creates Playwright storage state from AUTH_* values in .env.

```bash
python -m enterprise_rag_playwright.cli bootstrap-auth --base-url https://your-app.example.com
```

## scan-dom for protected apps

If AUTH_ENABLED=true and AUTH_BOOTSTRAP_ON_SCAN=true, scan-dom will log in automatically, save storage state, and then crawl protected pages.

```bash
python -m enterprise_rag_playwright.cli scan-dom --base-url https://your-app.example.com --workspace workspace
```
