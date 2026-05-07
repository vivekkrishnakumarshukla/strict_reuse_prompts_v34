from __future__ import annotations

import json
from pathlib import Path

from enterprise_rag_playwright.config import normalize_programming_language
from enterprise_rag_playwright.framework.language import extension_for_language, module_style_for_language
from enterprise_rag_playwright.utils.files import write_text


def _fixture_content(ext: str) -> str:
    if ext == '.ts':
        return """import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';

export const test = base.extend<{ app: { page: Page; context: BrowserContext } }>({
  app: async ({ page, context }, use) => {
    await use({ page, context });
  },
});

export { expect };
"""
    return """const { test: base, expect } = require('@playwright/test');

const test = base.extend({
  app: async ({ page, context }, use) => {
    await use({ page, context });
  },
});

module.exports = { test, expect };
"""


def _login_page_object(ext: str) -> str:
    if ext == '.ts':
        return """export const loginPageLocators = {
  // CSS/XPath locator for username field
  // CSS/XPath locator for password field
  // CSS/XPath locator for login button
};
"""
    return """exports.loginPageLocators = {
  // CSS/XPath locator for username field
  // CSS/XPath locator for password field
  // CSS/XPath locator for login button
};
"""


def _login_page(ext: str) -> str:
    if ext == '.ts':
        return """import { type Locator, type Page } from '@playwright/test';
import { loginPageLocators } from '../pageObjects/LoginPage';

export class LoginPage {
  constructor(private page: Page) {}

  private _resolveDefinition(definition: any): Locator {
    if (!definition) return this.page.locator('body');
    if (typeof definition === 'string') return this.page.locator(definition);
    if (typeof definition?.value === 'string') return this.page.locator(definition.value);
    return this.page.locator('body');
  }

  protected _resolveByKey(key: keyof typeof loginPageLocators): Locator {
    return this._resolveDefinition(loginPageLocators[key]);
  }

  async enterUsername(value: string): Promise<void> {
    // enter username from user.json to username input field/textbox
  }

  async enterPassword(value: string): Promise<void> {
    // enter password from user.json to password input field/textbox
  }

  async clickLoginButton(): Promise<void> {
    // click login button
  }
}
"""
    return """const { loginPageLocators } = require('../pageObjects/LoginPage');

class LoginPage {
  constructor(page) {
    this.page = page;
  }

  _resolveDefinition(definition) {
    if (!definition) return this.page.locator('body');
    if (typeof definition === 'string') return this.page.locator(definition);
    if (definition && typeof definition.value === 'string') return this.page.locator(definition.value);
    return this.page.locator('body');
  }

  _resolveByKey(key) {
    return this._resolveDefinition(loginPageLocators[key]);
  }

  async enterUsername(value) {
    // enter username from user.json to username input field/textbox
  }

  async enterPassword(value) {
    // enter password from user.json to password input field/textbox
  }

  async clickLoginButton() {
    // click login button
  }
}

module.exports = { LoginPage };
"""


def _config_content(ext: str) -> str:
    if ext == '.ts':
        return """import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  timeout: 30000,
  outputDir: './test-results',
  preserveOutput: 'always',
  use: {
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure'
  },
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }]]
});
"""
    return """// @ts-check
const { defineConfig } = require('@playwright/test');

module.exports = defineConfig({
  testDir: './tests',
  timeout: 30000,
  outputDir: './test-results',
  preserveOutput: 'always',
  use: {
    headless: true,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure'
  },
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }]]
});
"""


def _package_json(language: str) -> dict:
    language = normalize_programming_language(language)
    scripts = {
        'test': 'playwright test',
        'test:headed': 'playwright test --headed',
        'report': 'playwright show-report',
    }
    dev_dependencies = {'@playwright/test': '^1.55.0'}
    if language == 'typescript':
        scripts['typecheck'] = 'tsc --noEmit'
        dev_dependencies['typescript'] = '^5.8.3'
    return {
        'name': f'enterprise-playwright-{language if language != "auto" else "javascript"}-framework',
        'version': '1.0.0',
        'private': True,
        'scripts': scripts,
        'devDependencies': dev_dependencies,
    }


def _tsconfig() -> str:
    return json.dumps(
        {
            'compilerOptions': {
                'target': 'ES2020',
                'module': 'commonjs',
                'moduleResolution': 'node',
                'types': ['node', '@playwright/test'],
                'esModuleInterop': True,
                'resolveJsonModule': True,
                'strict': False,
                'skipLibCheck': True,
                'baseUrl': '.',
            },
            'include': [
                'pages/**/*.ts',
                'pageObjects/**/*.ts',
                'tests/**/*.ts',
                'testFixtures/**/*.ts',
                'utils/**/*.ts',
                'playwright.config.ts',
            ],
        },
        indent=2,
    ) + '\n'


def bootstrap_playwright_framework(framework_dir: Path, programming_language: str) -> dict:
    language = normalize_programming_language(programming_language)
    if language == 'auto':
        language = 'javascript'
    ext = extension_for_language(language)
    framework_dir.mkdir(parents=True, exist_ok=True)
    for folder in ('pages', 'pageObjects', 'tests', 'testFixtures', 'utils', 'data', 'reporting'):
        (framework_dir / folder).mkdir(parents=True, exist_ok=True)

    write_text(framework_dir / 'package.json', json.dumps(_package_json(language), indent=2) + '\n')
    write_text(framework_dir / f'playwright.config{ext}', _config_content(ext))
    write_text(framework_dir / 'testFixtures' / f'base.fixture{ext}', _fixture_content(ext))
    write_text(framework_dir / 'pageObjects' / f'LoginPage{ext}', _login_page_object(ext))
    write_text(framework_dir / 'pages' / f'LoginPage{ext}', _login_page(ext))
    if ext == '.ts':
        write_text(framework_dir / 'tsconfig.json', _tsconfig())

    return {
        'framework_dir': str(framework_dir),
        'programming_language': language,
        'module_style': module_style_for_language(language),
        'extension': ext,
    }
