import { expect, type Locator, type Page } from '@playwright/test';
import { dashboardPageLocators } from '../pageObjects/DashboardPage';

export class DashboardPage {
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

  protected _resolveByKey(key: keyof typeof dashboardPageLocators): Locator {
    return this._resolveDefinition(dashboardPageLocators[key]);
  }

  async verifyInventoryVisible(): Promise<void> {
    await expect(this._resolveByKey('inventoryList')).toBeVisible();
  }

  async openMenu(): Promise<void> {
    await this._resolveByKey('burgerMenuButton').click();
  }
}
