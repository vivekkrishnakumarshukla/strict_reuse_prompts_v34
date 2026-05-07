const { test: base, expect } = require('@playwright/test');

const test = base.extend({
  app: async ({ page, context }, use) => {
    await use({ page, context });
  },
});

module.exports = { test, expect };
