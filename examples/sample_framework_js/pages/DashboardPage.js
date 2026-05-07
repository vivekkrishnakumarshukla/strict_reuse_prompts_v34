const { expect } = require('@playwright/test');
const { dashboardPageLocators } = require('../pageObjects/DashboardPage');

class DashboardPage {
  constructor(page) {
    this.page = page;
  }

  _resolveDefinition(definition) {
    if (!definition) return this.page.locator('body');
    if (typeof definition === 'string') return this.page.locator(definition);
    if (definition.kind === 'role') return this.page.getByRole(definition.role, definition.options || {});
    if (definition.kind === 'label') return this.page.getByLabel(definition.value);
    if (definition.kind === 'placeholder') return this.page.getByPlaceholder(definition.value);
    if (definition.kind === 'text') return this.page.getByText(definition.value, definition.options || {});
    if (definition.kind === 'testid') return this.page.locator(definition.fallback || `[data-testid="${definition.value}"]`);
    return this.page.locator(definition.fallback || definition.value || 'body');
  }

  _resolveByKey(key) {
    return this._resolveDefinition(dashboardPageLocators[key]);
  }

  async verifyInventoryVisible() {
    await expect(this._resolveByKey('inventoryList')).toBeVisible();
  }

  async openMenu() {
    await this._resolveByKey('burgerMenuButton').click();
  }
}

module.exports = { DashboardPage };
