# V34 Prompt Ownership and Naming Rules

## Goal
The framework treats existing `pageObjects/<Page>.js|ts` and `pages/<Page>.js|ts` as **owned files**.

- `pageObjects/` = locators only
- `pages/` = methods only
- tests call methods only
- existing finalized locators/methods are reused and not duplicated

## Recommended locator prompt format
Use **one line per locator prompt** in the correct `pageObjects/<Page>.js|ts` file.

### Best format (explicit key + description)
```js
exports.dashboardLocators = {
  // LOCATOR: newButtonButton | <+New> button
  // LOCATOR: userNameInput | <UserName> input box
};
```

This gives the framework:
- exact file ownership
- exact key name
- exact prompt text
- exact prompt order

### Supported shorthand formats
```js
// [newButtonButton] <+New> button
// userNameInput :: <UserName> input box
// <+New> button
// <UserName> input box
```

The first format is the most reliable and avoids key collisions.

## Recommended page method style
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

## Guided capture advice
When running `start-guided-capture`:
1. visit the page that owns the prompts
2. touch the controls in the same order as the locator prompts where possible
3. close the browser when done
4. run `save-captured-locators`
5. run `materialize-pageobjects`

## Reuse rule
If a locator key already exists in `pageObjects/<Page>.js|ts`, the system reuses it.
If a method already exists in `pages/<Page>.js|ts`, the system reuses it.

## Exact coverage rule
For existing locator files with prompt comments, the framework should generate exactly one locator per prompt line.
If guided capture missed an element, the framework now writes a heuristic XPath placeholder instead of silently skipping that prompt.
