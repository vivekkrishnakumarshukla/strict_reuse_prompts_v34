import { expect, type Locator, type Page } from '@playwright/test';
import { loginPageLocators } from '../pageObjects/LoginPage';

export class LoginPage {
  constructor(private page: Page) {}

  private _resolveDefinition(definition: any): Locator {
    if (!definition) return this.page.locator('body');
    if (typeof definition === 'string') return this.page.locator(definition);
    if (definition.kind === 'role') return this.page.getByRole(definition.role, definition.options || {});
    if (definition.kind === 'label') return this.page.getByLabel(definition.value);
    if (definition.kind === 'placeholder') return this.page.getByPlaceholder(definition.value);
    if (definition.kind === 'text') return this.page.getByText(definition.value, definition.options || {});
    if (definition.kind === 'testid') return this.page.locator(definition.fallback || `[data-testid="${definition.value}"]`);
    return this.page.locator(definition.fallback || definition.value || 'body');
  }

  protected _resolveByKey(key: keyof typeof loginPageLocators): Locator {
    return this._resolveDefinition(loginPageLocators[key]);
  }

  async open(url: string): Promise<void> {
    await this.page.goto(url);
    await expect(this.page).toHaveTitle(/Swag Labs/i);
  }

  async enterUsername(value: string): Promise<void> {
    await this._resolveByKey('usernameInput').fill(value);
  }

  async enterPassword(value: string): Promise<void> {
    await this._resolveByKey('passwordInput').fill(value);
  }

  async clickLoginButton(): Promise<void> {
    await this._resolveByKey('loginButton').click();
  }
}
