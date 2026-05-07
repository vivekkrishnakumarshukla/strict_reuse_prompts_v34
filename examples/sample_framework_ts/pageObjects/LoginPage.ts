export const loginPageLocators = {
  // Existing stable auth locators
  usernameInput: { kind: 'selector', value: "[data-test='username']" },
  passwordInput: { kind: 'selector', value: "[data-test='password']" },
  loginButton: { kind: 'selector', value: "[data-test='login-button']" },
} as const;
