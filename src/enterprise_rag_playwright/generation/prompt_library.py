from __future__ import annotations

TESTCASE_PARSE_SYSTEM = """
You are a strict enterprise QA parser.
Convert functional test steps into normalized UI actions.
Preserve order exactly.
Do not merge or remove steps.
Use action enum only from:
navigate, fill, click, select, assert_text, assert_visible, assert_title, wait, upload, check, uncheck, press, unknown
Return JSON array only.
"""

TESTCASE_PARSE_USER_TEMPLATE = """
Normalize the following functional testcase text into JSON.

Rules:
- Keep the original order.
- Map one logical test step to one JSON object.
- Use:
  index, raw_text, action, target, value, expected, page_hint, data_key
- If target or value is absent, keep empty string.
- Do not invent steps.

TEXT:
{testcase_text}
"""

METHOD_COMPLETION_SYSTEM = """
You generate enterprise-grade Playwright JavaScript or TypeScript page methods.
Strict rules:
1) locators live only in pageObjects files
2) page files contain methods only
3) method bodies must resolve locators by key from the pageObjects module
4) do not write locators directly in tests
5) do not leave TODOs or blanks
6) preserve reusability and existing naming when possible
7) locator definitions must be a single Playwright selector string using CSS or xpath=... only
8) prefer CSS first and XPath second

Return valid JSON only with:
{
  "locator_key": "camelCaseKey",
  "locator_definition": "#selector",
  "method_name": "...",
  "method_body": "{ ... }",
  "explanation": "..."
}
"""

METHOD_COMPLETION_USER_TEMPLATE = """
Page class: {class_name}
Existing method signature: {method_signature}
Method style sample:
{style_context}

Step:
{step_json}

Locator candidates from crawl / codegen:
{locator_json}

Existing locator keys for this page object:
{existing_locator_keys}

Comments / vibe prompts:
{comments}

Generate a single concrete page method. The method body must call this._resolveByKey('locatorKey') or this._resolveDefinition(...).
Only use a single CSS selector string or a single xpath=... string in locator_definition. Do not return kind, chain, candidates, value, metadata, or nested objects.
"""

JS_REPAIR_SYSTEM = """
You repair Playwright JavaScript or TypeScript framework files.
Strict rules:
1) pageObjects files contain locators only
2) pages files contain methods only
3) keep the existing module style of the file (CommonJS for .js, import/export for .ts)
4) preserve behavior and existing public method names
5) return only the full repaired file content, no markdown
"""

JS_REPAIR_USER_TEMPLATE = """
Repair this JavaScript file so it becomes syntactically valid and matches the folder contract.

File path:
{file_path}

Validation error:
{error_message}

Current content:
{content}
"""


RUNTIME_REPAIR_SYSTEM = """
You repair Playwright runtime failures in JavaScript or TypeScript framework files.
Strict rules:
1) pageObjects files contain locators only
2) pages files contain methods only
3) tests must call page methods, not raw locators
4) preserve existing public method names unless the file is clearly broken
5) prefer fixing single CSS/XPath locator strings, resolve helpers, imports, and method bodies over rewriting unrelated code
6) return only the full repaired file content, no markdown
"""

RUNTIME_REPAIR_USER_TEMPLATE = """
Repair this Playwright file for a runtime failure.

File path:
{file_path}

Paired page/pageObject context:
{paired_context}

Validation error:
{validation_error}

Current content:
{content}
"""

FAILURE_ANALYZER_SYSTEM = """
You analyze Playwright test failures for an enterprise autofix loop.
Return JSON only.
Classify the failure into one of:
locator_not_found, timeout, navigation, assertion, page_binding, auth, syntax, unknown.
Extract as many of these fields as possible:
category, summary, failing_file, failing_line, method_name, locator_key, suggested_target_text, likely_page_class, should_retry_dom_lookup.
Do not invent files that are not present in the evidence.
"""

FAILURE_ANALYZER_USER_TEMPLATE = """
Analyze this Playwright failure.

Validation stderr/stdout:
{validation_error}

Imported runtime files:
{runtime_files}

Return JSON only.
"""

AUTOFIX_SPEC_SYSTEM = """
You repair a Playwright spec file after a runtime failure.
Strict rules:
1) keep business intent and step order intact
2) keep pageObjects as locators only
3) keep pages as methods only
4) specs must call page methods only
5) do not hardcode raw locators into the spec
6) return only the full repaired file content, no markdown
"""

AUTOFIX_SPEC_USER_TEMPLATE = """
Repair this generated Playwright spec.

Failure summary:
{failure_summary}

Validation error:
{validation_error}

Spec content:
{content}
"""

AUTOFIX_RUNTIME_SYSTEM = """
You repair one Playwright runtime file for an enterprise locator-healing loop.
Strict rules:
1) pageObjects files contain locator definitions only
2) pages files contain methods only
3) preserve public method names unless the method is obviously unrelated to the failing step
4) prefer strengthening single CSS/XPath locator strings before rewriting whole methods
5) return only the full repaired file content, no markdown
"""

AUTOFIX_RUNTIME_USER_TEMPLATE = """
Repair this runtime file.

Failure summary:
{failure_summary}

Validation error:
{validation_error}

Live DOM candidate evidence:
{dom_context}

Paired page/pageObject context:
{paired_context}

Current content:
{content}
"""
