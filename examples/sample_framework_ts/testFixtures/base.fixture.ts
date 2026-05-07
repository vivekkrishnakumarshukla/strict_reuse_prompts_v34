import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';

export const test = base.extend<{ app: { page: Page; context: BrowserContext } }>({
  app: async ({ page, context }, use) => {
    await use({ page, context });
  },
});

export { expect };
