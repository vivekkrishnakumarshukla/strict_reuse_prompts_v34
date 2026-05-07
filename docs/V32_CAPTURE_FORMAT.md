# V32 Prompt Format For Exact Locator Coverage

Use the existing files as the source of truth.

## pageObjects/<Page>.js
Write one prompt per required locator, in the exact order you want them captured.

Recommended format:

```js
exports.dashboardLocators = {
  // LOCATOR: <+New> button
  // LOCATOR: <UserName> input box
};
```

The system reads these comment prompts in order and tries to map your guided-capture events in the same order.

## pages/<Page>.js
Write only the method signatures you want implemented.

```js
class DashboardPage {
  constructor(page) {
    this.page = page;
  }

  async clickNewButton() {
    // click <+New> button
  }

  async enterUserName(value) {
    // enter the username value in username input box
  }
}
```

Rules:
- only listed prompts are materialized in pageObjects
- only listed method signatures are implemented in pages
- guided capture should touch the required controls in the same page order and the same prompt order when possible
- stored selector format is simple XPath string only, for example:
  - `xpath=//*[@id="login-button"]`

## Execution order
1. `start-guided-capture`
2. manually touch the required controls page by page in the same order as the prompts
3. close the browser
4. `save-captured-locators`
5. `materialize-pageobjects`
6. `generate-tests-from-catalog`
